"""Upload a PDF (queued for the worker), check its status, list documents, serve the original.

ADRs 0020, 0021, 0025.
"""

import asyncio
import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text

from omnilens_api import jobs
from omnilens_api.db import Conn
from omnilens_api.ingest.pipeline import original_path

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: int
    filename: str
    sha256: str
    status: str  # queued | processing | ready | failed
    error: str | None
    media_type: str  # pdf | video
    page_count: int | None  # PDFs only; unknown until the worker has read the file
    duration_s: float | None  # videos only; known once transcribed
    chunk_count: int


class TranscriptLine(BaseModel):
    start_s: float
    end_s: float
    text: str


class UploadOut(DocumentOut):
    already_uploaded: bool


_SELECT = """
    SELECT d.id, d.filename, d.sha256, d.status, d.error, d.media_type, d.page_count,
           d.duration_s,
           (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
    FROM documents d
"""
_FIND_BY_SHA = text(_SELECT + " WHERE d.sha256 = :sha256")
_FIND_BY_ID = text(_SELECT + " WHERE d.id = :id")


def _safe_filename(name: str | None) -> str:
    # Display only: files on disk are named by sha256, never by what the client sent.
    return Path((name or "upload.pdf").replace("\\", "/")).name[:255] or "upload.pdf"


_READ_SIZE = 1024 * 1024  # read uploads 1 MB at a time instead of all at once


def _sniff(head: bytes) -> str:
    """PDF or video, from the file's first bytes. The client's Content-Type is never trusted."""
    if b"%PDF-" in head[:1024]:  # the spec allows the marker anywhere in the first 1024 bytes
        return "pdf"
    # MP4/MOV (ISO base media): bytes 4-8 are the box type "ftyp". WebM/MKV use another
    # container and are not accepted yet.
    if head[4:8] == b"ftyp":
        return "video"
    raise HTTPException(415, "Only PDF and MP4 files are accepted")


async def _receive(file: UploadFile, request: Request) -> tuple[str, str]:
    """Save the upload under its content hash. Returns (sha256, media_type).

    Streams: hash and write 1 MB at a time, so a 200 MB video never sits in memory. It goes
    to a temp file first and is renamed into place at the end, so a crash or a rejected
    upload never leaves a partial file under a real name.
    """
    directory: Path = request.app.state.uploads_dir
    head = await file.read(_READ_SIZE)
    media_type = _sniff(head)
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
    return sha256, media_type


@router.post("", response_model=UploadOut, status_code=202)
async def upload_document(
    file: UploadFile, request: Request, response: Response, conn: Conn
) -> UploadOut:
    """Save the file and a job, then answer at once (202 Accepted = "queued, not done").

    The worker does the slow part. Poll `GET /documents/{id}` until status is ready/failed.
    """
    # The file goes to disk BEFORE the database rows, so a job never points at a missing
    # file. A crash in between leaves an unreferenced file, which is harmless.
    sha256, media_type = await _receive(file, request)
    filename = _safe_filename(file.filename)
    job_kind = "ingest_pdf" if media_type == "pdf" else "ingest_video"

    doc_id = (
        await conn.execute(
            text(
                """
                INSERT INTO documents (filename, sha256, media_type)
                VALUES (:filename, :sha256, :media_type)
                ON CONFLICT (sha256) DO NOTHING RETURNING id
                """
            ),
            {"filename": filename, "sha256": sha256, "media_type": media_type},
        )
    ).scalar_one_or_none()
    if doc_id is not None:
        # Same transaction as the document row: both exist or neither does.
        await jobs.enqueue(conn, job_kind, {"document_id": doc_id})
        await conn.commit()
        row = (await conn.execute(_FIND_BY_ID, {"id": doc_id})).one()
        return UploadOut(**row._mapping, already_uploaded=False)

    # Same bytes uploaded before: reuse that document instead of doing the work again.
    await conn.rollback()
    row = (await conn.execute(_FIND_BY_SHA, {"sha256": sha256})).one()
    if row.status == "failed":
        # Re-uploading a failed document is the user's "try again".
        await conn.execute(
            text("UPDATE documents SET status = 'queued', error = NULL WHERE id = :id"),
            {"id": row.id},
        )
        await jobs.enqueue(conn, job_kind, {"document_id": row.id})
        await conn.commit()
        row = (await conn.execute(_FIND_BY_ID, {"id": row.id})).one()
        return UploadOut(**row._mapping, already_uploaded=False)
    response.status_code = 200
    return UploadOut(**row._mapping, already_uploaded=True)


@router.get("", response_model=list[DocumentOut])
async def list_documents(conn: Conn) -> list[DocumentOut]:
    rows = await conn.execute(text(_SELECT + " ORDER BY d.id"))
    return [DocumentOut(**r._mapping) for r in rows]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: int, conn: Conn) -> DocumentOut:
    row = (await conn.execute(_FIND_BY_ID, {"id": document_id})).first()
    if row is None:
        raise HTTPException(404, "No such document")
    return DocumentOut(**row._mapping)


@router.post("/{document_id}/reprocess", response_model=DocumentOut, status_code=202)
async def reprocess_document(document_id: int, conn: Conn) -> DocumentOut:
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
                WHERE id = :id AND status IN ('ready', 'failed')
                RETURNING media_type
                """
            ),
            {"id": document_id},
        )
    ).scalar_one_or_none()
    if media_type is None:
        exists = (
            await conn.execute(text("SELECT 1 FROM documents WHERE id = :id"), {"id": document_id})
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
    row = (await conn.execute(_FIND_BY_ID, {"id": document_id})).one()
    return DocumentOut(**row._mapping)


@router.get("/{document_id}/transcript", response_model=list[TranscriptLine])
async def get_transcript(document_id: int, conn: Conn) -> list[TranscriptLine]:
    """Every sentence of a video with its own time, for the player's transcript panel.

    Chunks overlap by one sentence, so the same sentence is stored in two chunks: it is listed
    once. A video processed before per-sentence times were stored has no `segments`; its
    chunks are returned instead (coarser, but the panel still works until it is reprocessed).
    """
    doc = (
        await conn.execute(
            text("SELECT media_type FROM documents WHERE id = :id"), {"id": document_id}
        )
    ).first()
    if doc is None:
        raise HTTPException(404, "No such document")
    if doc.media_type != "video":
        raise HTTPException(404, "Only videos have a transcript")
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
async def get_document_file(document_id: int, request: Request, conn: Conn) -> FileResponse:
    """The original uploaded bytes, for the in-browser viewer (react-pdf, ADR 0025).

    The path on disk comes from the stored sha256, never from anything the client sent, so
    there is no way to ask for a file outside the uploads directory. FileResponse supports
    HTTP Range requests (206 Partial Content), which pdf.js uses to fetch only the parts of
    a large PDF it needs, and which the video player will need in step 7.
    """
    row = (
        await conn.execute(
            text("SELECT filename, sha256, media_type FROM documents WHERE id = :id"),
            {"id": document_id},
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such document")
    path = original_path(request.app.state.uploads_dir, row.sha256, row.media_type)
    if not path.is_file():
        raise HTTPException(404, "The original file is missing from storage")
    return FileResponse(
        path,
        media_type="application/pdf" if row.media_type == "pdf" else "video/mp4",
        filename=row.filename,
        # inline = show it in the browser; attachment would force a download.
        content_disposition_type="inline",
        # Same bytes forever (the name IS the content hash), so the browser may cache it.
        headers={"Cache-Control": "private, max-age=86400"},
    )
