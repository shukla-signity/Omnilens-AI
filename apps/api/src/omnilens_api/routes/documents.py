"""Upload a PDF (queued for the worker), check its status, list documents, serve the original.

ADRs 0020, 0021, 0025.
"""

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from omnilens_api import conversations as chats
from omnilens_api import jobs
from omnilens_api.auth import CurrentUser
from omnilens_api.db import Conn
from omnilens_api.ingest.pipeline import original_path

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: int
    filename: str
    sha256: str
    status: str  # queued | processing | ready | failed
    error: str | None
    media_type: str  # pdf | video | audio
    mime_type: str | None  # what the upload check recognised; None for files from before P3.5
    page_count: int | None  # PDFs only; unknown until the worker has read the file
    duration_s: float | None  # videos only; known once transcribed
    chunk_count: int
    version: int  # 1, 2, 3... (ADR 0035)
    version_of: int | None  # the version this one replaces
    superseded: bool  # a newer version exists: the library hides it, citations still open it


class TranscriptLine(BaseModel):
    start_s: float
    end_s: float
    text: str


class UploadOut(DocumentOut):
    already_uploaded: bool


_SELECT = """
    SELECT d.id, d.filename, d.sha256, d.status, d.error, d.media_type, d.mime_type,
           d.page_count,
           d.duration_s, d.version, d.version_of,
           (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count,
           EXISTS (SELECT 1 FROM documents n WHERE n.version_of = d.id) AS superseded
    FROM documents d
"""
# Every lookup names the owner (ADR 0037). Another user's document is simply "not found".
_FIND_BY_SHA = text(_SELECT + " WHERE d.sha256 = :sha256 AND d.user_id = :u")
_FIND_BY_ID = text(_SELECT + " WHERE d.id = :id AND d.user_id = :u")


async def _delete_file_if_unused(conn: Conn, directory: Path, sha256: str, media_type: str) -> None:
    """Two users with identical files share one copy on disk: keep it while anyone needs it."""
    in_use = await conn.execute(
        text("SELECT 1 FROM documents WHERE sha256 = :s LIMIT 1"), {"s": sha256}
    )
    if in_use.first() is None:
        original_path(directory, sha256, media_type).unlink(missing_ok=True)


def _safe_filename(name: str | None) -> str:
    # Display only: files on disk are named by sha256, never by what the client sent.
    return Path((name or "upload.pdf").replace("\\", "/")).name[:255] or "upload.pdf"


_READ_SIZE = 1024 * 1024  # read uploads 1 MB at a time instead of all at once


# Audio brands inside an ISO-base-media `ftyp` box: an .m4a/.m4b has no video track.
_AUDIO_BRANDS = {b"M4A ", b"M4B ", b"M4P "}


def _sniff(head: bytes) -> tuple[str, str]:
    """(media_type, MIME type) from the file's first bytes ("magic numbers").

    The client's Content-Type and file name are never trusted: both are whatever the
    browser or an attacker says. The bytes are what the decoder will actually read.
    """
    # ISO base media (MP4, MOV, M4A): bytes 4-8 are the box type "ftyp", 8-12 the brand.
    if head[4:8] == b"ftyp":
        if head[8:12] in _AUDIO_BRANDS:
            return "audio", "audio/mp4"
        return "video", "video/mp4"
    # WAV: a RIFF container whose form type is WAVE.
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio", "audio/wav"
    # MP3: an ID3 tag, or straight away an MPEG audio frame (11 sync bits set: 0xFFE).
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio", "audio/mpeg"
    # WebM / Matroska: the EBML magic number. What browser screen recorders produce.
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video", "video/webm"
    # Last, because the PDF spec allows the marker anywhere in the first 1024 bytes: checked
    # first, any file that merely contains it would be taken for a PDF.
    if b"%PDF-" in head[:1024]:
        return "pdf", "application/pdf"
    raise HTTPException(415, "Accepted files: PDF, MP4/MOV/WebM video, MP3/WAV/M4A audio")


async def _receive(file: UploadFile, request: Request) -> tuple[str, str, str]:
    """Save the upload under its content hash. Returns (sha256, media_type, mime_type).

    Streams: hash and write 1 MB at a time, so a 200 MB video never sits in memory. It goes
    to a temp file first and is renamed into place at the end, so a crash or a rejected
    upload never leaves a partial file under a real name.
    """
    directory: Path = request.app.state.uploads_dir
    head = await file.read(_READ_SIZE)
    media_type, mime_type = _sniff(head)
    limit: int = (
        request.app.state.max_upload_bytes
        if media_type == "pdf"
        else request.app.state.max_video_upload_bytes
    )
    hasher = hashlib.sha256()
    size = 0
    tmp = directory / f".{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("wb") as out:
            chunk = head
            while chunk:
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File is larger than {limit // (1024 * 1024)} MB")
                hasher.update(chunk)
                await asyncio.to_thread(out.write, chunk)
                chunk = await file.read(_READ_SIZE)
        sha256 = hasher.hexdigest()
        target = original_path(directory, sha256, media_type)
        if target.exists():
            tmp.unlink()  # same bytes uploaded before: keep the one we have
        else:
            tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return sha256, media_type, mime_type


@router.post("", response_model=UploadOut, status_code=202)
async def upload_document(
    file: UploadFile,
    request: Request,
    response: Response,
    conn: Conn,
    user: CurrentUser,
    conversation_id: Annotated[int | None, Form()] = None,
) -> UploadOut:
    """Save the file and a job, then answer at once (202 Accepted = "queued, not done").

    The worker does the slow part. Poll `GET /documents/{id}` until status is ready/failed.
    With `conversation_id` (P3.5) the document joins that chat right away: until the worker
    is done it simply has no chunks, so the chat's questions don't find it yet.
    """
    if conversation_id is not None and not await chats.exists(conn, conversation_id, user.id):
        raise HTTPException(404, "No such conversation")
    # The file goes to disk BEFORE the database rows, so a job never points at a missing
    # file. A crash in between leaves an unreferenced file, which is harmless.
    sha256, media_type, mime_type = await _receive(file, request)
    filename = _safe_filename(file.filename)
    # Audio and video share one pipeline: transcribe, window, embed.
    job_kind = "ingest_pdf" if media_type == "pdf" else "ingest_video"

    doc_id = (
        await conn.execute(
            text(
                """
                INSERT INTO documents (filename, sha256, media_type, mime_type, user_id)
                VALUES (:filename, :sha256, :media_type, :mime_type, :u)
                ON CONFLICT (user_id, sha256) DO NOTHING RETURNING id
                """
            ),
            {
                "filename": filename,
                "sha256": sha256,
                "media_type": media_type,
                "mime_type": mime_type,
                "u": user.id,
            },
        )
    ).scalar_one_or_none()
    if doc_id is not None:
        # Same transaction as the document row: both exist or neither does.
        await jobs.enqueue(conn, job_kind, {"document_id": doc_id})
        if conversation_id is not None:
            await chats.attach(conn, conversation_id, [doc_id])
        await conn.commit()
        row = (await conn.execute(_FIND_BY_ID, {"id": doc_id, "u": user.id})).one()
        return UploadOut(**row._mapping, already_uploaded=False)

    # Same bytes uploaded before: reuse that document instead of doing the work again.
    await conn.rollback()
    row = (await conn.execute(_FIND_BY_SHA, {"sha256": sha256, "u": user.id})).one()
    if conversation_id is not None:
        # The same file uploaded into another chat: link the document we already have.
        await chats.attach(conn, conversation_id, [row.id])
        await conn.commit()
    if row.status == "failed":
        # Re-uploading a failed document is the user's "try again".
        await conn.execute(
            text("UPDATE documents SET status = 'queued', error = NULL WHERE id = :id"),
            {"id": row.id},
        )
        await jobs.enqueue(conn, job_kind, {"document_id": row.id})
        await conn.commit()
        row = (await conn.execute(_FIND_BY_ID, {"id": row.id, "u": user.id})).one()
        return UploadOut(**row._mapping, already_uploaded=False)
    response.status_code = 200
    return UploadOut(**row._mapping, already_uploaded=True)


@router.post("/{document_id}/versions", response_model=DocumentOut, status_code=202)
async def upload_version(
    document_id: int, file: UploadFile, request: Request, conn: Conn, user: CurrentUser
) -> DocumentOut:
    """Upload a new version of a document (ADR 0035): an extended or corrected file.

    The new version is queued like any upload. For a PDF the worker parses only the pages
    that changed (ADR 0036). When it is ready, every chat moves from the old version to it.
    """
    prev = (
        await conn.execute(
            text(
                "SELECT d.media_type, d.version, d.status, "
                "EXISTS (SELECT 1 FROM documents n WHERE n.version_of = d.id) AS superseded "
                "FROM documents d WHERE d.id = :id AND d.user_id = :u"
            ),
            {"id": document_id, "u": user.id},
        )
    ).first()
    if prev is None:
        raise HTTPException(404, "No such document")
    if prev.superseded:
        raise HTTPException(409, "A newer version exists: upload to the newest one")
    # Chats move to a version when it is ready, from the one before it. Stacking versions on
    # one that never got there would leave them behind.
    if prev.status == "failed":
        raise HTTPException(409, "This version failed to process: reprocess or delete it first")
    if prev.status != "ready":
        raise HTTPException(
            409, "This version is still being processed: upload the next one when it is ready"
        )
    sha256, media_type, mime_type = await _receive(file, request)
    same_kind = media_type == prev.media_type or {media_type, prev.media_type} <= {"video", "audio"}
    if not same_kind:
        # _receive already stored it; nothing will point at it, so don't keep an orphan.
        await _delete_file_if_unused(conn, request.app.state.uploads_dir, sha256, media_type)
        raise HTTPException(
            415, f"A new version of a {prev.media_type} must be a {prev.media_type}"
        )
    try:
        doc_id = (
            await conn.execute(
                text(
                    """
                    INSERT INTO documents
                        (filename, sha256, media_type, mime_type, version_of, version, user_id)
                    VALUES (:filename, :sha256, :media_type, :mime_type, :prev, :version, :u)
                    ON CONFLICT (user_id, sha256) DO NOTHING RETURNING id
                    """
                ),
                {
                    "filename": _safe_filename(file.filename),
                    "sha256": sha256,
                    "media_type": media_type,
                    "mime_type": mime_type,
                    "prev": document_id,
                    "version": prev.version + 1,
                    "u": user.id,
                },
            )
        ).scalar_one_or_none()
    except IntegrityError as exc:  # documents_one_successor: another upload got there first
        await conn.rollback()
        raise HTTPException(409, "A newer version exists: upload to the newest one") from exc
    if doc_id is None:
        await conn.rollback()
        raise HTTPException(409, "This exact file is already uploaded")
    kind = "ingest_pdf" if media_type == "pdf" else "ingest_video"
    await jobs.enqueue(conn, kind, {"document_id": doc_id})
    await conn.commit()
    row = (await conn.execute(_FIND_BY_ID, {"id": doc_id, "u": user.id})).one()
    return DocumentOut(**row._mapping)


@router.get("", response_model=list[DocumentOut])
async def list_documents(conn: Conn, user: CurrentUser) -> list[DocumentOut]:
    rows = await conn.execute(text(_SELECT + " WHERE d.user_id = :u ORDER BY d.id"), {"u": user.id})
    return [DocumentOut(**r._mapping) for r in rows]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: int, conn: Conn, user: CurrentUser) -> DocumentOut:
    row = (await conn.execute(_FIND_BY_ID, {"id": document_id, "u": user.id})).first()
    if row is None:
        raise HTTPException(404, "No such document")
    return DocumentOut(**row._mapping)


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: int, request: Request, conn: Conn, user: CurrentUser
) -> Response:
    """Delete a document everywhere: its chunks, parents and chat links (all ON DELETE
    CASCADE), its queued jobs, and the original file.

    Chats that used it keep their messages; their source snapshots still show the cited
    text, but the page or player can no longer open. Refused (409) while the worker is
    processing it, since the worker is writing its chunks at that moment.
    """
    # FOR UPDATE locks the row until we commit, so the worker can't start on it meanwhile.
    row = (
        await conn.execute(
            text(
                "SELECT status, sha256, media_type FROM documents"
                " WHERE id = :id AND user_id = :u FOR UPDATE"
            ),
            {"id": document_id, "u": user.id},
        )
    ).first()
    if row is None:
        await conn.rollback()
        raise HTTPException(404, "No such document")
    if row.status == "processing":
        await conn.rollback()
        raise HTTPException(409, "This document is being processed; delete it when it is done")
    # Jobs point at documents through JSON, not a foreign key, so nothing cascades to them.
    await conn.execute(
        text(
            "DELETE FROM jobs WHERE status = 'queued' AND (payload->>'document_id')::bigint = :id"
        ),
        {"id": document_id},
    )
    await conn.execute(text("DELETE FROM documents WHERE id = :id"), {"id": document_id})
    await conn.commit()
    # The file goes AFTER the commit: if the commit failed, the document must keep its file.
    # (A crash in between leaves an orphan file, which is harmless, the same as on upload.)
    await _delete_file_if_unused(conn, request.app.state.uploads_dir, row.sha256, row.media_type)
    return Response(status_code=204)


@router.post("/{document_id}/reprocess", response_model=DocumentOut, status_code=202)
async def reprocess_document(document_id: int, conn: Conn, user: CurrentUser) -> DocumentOut:
    """Run ingestion again on a stored file (replaces its chunks; the worker does the work).

    Needed when the pipeline learned something new about files we already hold: videos
    processed before per-sentence times were stored have no `segments`, and uploading the same
    file again does nothing for a `ready` document (same hash = same document, no new job).
    """
    # ONE statement both checks the state and claims the document, so two clicks at once
    # cannot queue two jobs: only the first UPDATE finds status 'ready'/'failed'.
    media_type = (
        await conn.execute(
            text(
                """
                UPDATE documents SET status = 'queued', error = NULL
                WHERE id = :id AND user_id = :u AND status IN ('ready', 'failed')
                RETURNING media_type
                """
            ),
            {"id": document_id, "u": user.id},
        )
    ).scalar_one_or_none()
    if media_type is None:
        exists = (
            await conn.execute(
                text("SELECT 1 FROM documents WHERE id = :id AND user_id = :u"),
                {"id": document_id, "u": user.id},
            )
        ).first()
        await conn.rollback()
        if exists is None:
            raise HTTPException(404, "No such document")
        raise HTTPException(409, "This document is still being processed")
    await jobs.enqueue(
        conn,
        "ingest_pdf" if media_type == "pdf" else "ingest_video",
        {"document_id": document_id},
    )
    await conn.commit()  # status change and job exist together, or not at all
    row = (await conn.execute(_FIND_BY_ID, {"id": document_id, "u": user.id})).one()
    return DocumentOut(**row._mapping)


@router.get("/{document_id}/transcript", response_model=list[TranscriptLine])
async def get_transcript(document_id: int, conn: Conn, user: CurrentUser) -> list[TranscriptLine]:
    """Every sentence of a video with its own time, for the player's transcript panel.

    Chunks overlap by one sentence, so the same sentence is stored in two chunks: it is listed
    once. A video processed before per-sentence times were stored has no `segments`; its
    chunks are returned instead (coarser, but the panel still works until it is reprocessed).
    """
    doc = (
        await conn.execute(
            text("SELECT media_type FROM documents WHERE id = :id AND user_id = :u"),
            {"id": document_id, "u": user.id},
        )
    ).first()
    if doc is None:
        raise HTTPException(404, "No such document")
    if doc.media_type not in ("video", "audio"):
        raise HTTPException(404, "Only videos and audio have a transcript")
    rows = await conn.execute(
        text(
            "SELECT start_s, end_s, content, segments FROM chunks"
            " WHERE document_id = :id ORDER BY chunk_index"
        ),
        {"id": document_id},
    )
    lines: dict[tuple[float, str], TranscriptLine] = {}  # (start, text) de-duplicates the overlap
    for r in rows:
        if r.segments:
            entries = [(g["s"], g["e"], g["t"]) for g in r.segments]
        else:
            entries = [(r.start_s, r.end_s, r.content)]
        for start, end, line in entries:
            lines.setdefault((start, line), TranscriptLine(start_s=start, end_s=end, text=line))
    return sorted(lines.values(), key=lambda t: t.start_s)


@router.get("/{document_id}/file")
async def get_document_file(
    document_id: int, request: Request, conn: Conn, user: CurrentUser
) -> FileResponse:
    """The original uploaded bytes, for the in-browser viewer (react-pdf, ADR 0025).

    The path on disk comes from the stored sha256, never from anything the client sent, so
    there is no way to ask for a file outside the uploads directory. FileResponse supports
    HTTP Range requests (206 Partial Content), which pdf.js uses to fetch only the parts of
    a large PDF it needs, and which the video player will need in step 7.
    """
    row = (
        await conn.execute(
            text(
                "SELECT filename, sha256, media_type, mime_type FROM documents"
                " WHERE id = :id AND user_id = :u"
            ),
            {"id": document_id, "u": user.id},
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such document")
    path = original_path(request.app.state.uploads_dir, row.sha256, row.media_type)
    if not path.is_file():
        raise HTTPException(404, "The original file is missing from storage")
    return FileResponse(
        path,
        # Files stored before P3.5 have no mime_type: they can only be PDF or MP4.
        media_type=row.mime_type or ("application/pdf" if row.media_type == "pdf" else "video/mp4"),
        filename=row.filename,
        # inline = show it in the browser; attachment would force a download.
        content_disposition_type="inline",
        # The bytes never change, but who may see them does: the browser must ask again each
        # time (a logged-out or different user must not be served from its cache).
        # nosniff: never guess a different type from the content.
        headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"},
    )
