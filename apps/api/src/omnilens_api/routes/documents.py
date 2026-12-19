"""Upload a PDF (queued for the worker), check its status, list documents, serve the original.

ADRs 0020, 0021, 0025.
"""

import asyncio
import hashlib
import os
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
    page_count: int | None  # unknown until the worker has read the PDF
    chunk_count: int


class UploadOut(DocumentOut):
    already_uploaded: bool


_SELECT = """
    SELECT d.id, d.filename, d.sha256, d.status, d.error, d.page_count,
           (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
    FROM documents d
"""
_FIND_BY_SHA = text(_SELECT + " WHERE d.sha256 = :sha256")
_FIND_BY_ID = text(_SELECT + " WHERE d.id = :id")


def _safe_filename(name: str | None) -> str:
    # Display only: files on disk are named by sha256, never by what the client sent.
    return Path((name or "upload.pdf").replace("\\", "/")).name[:255] or "upload.pdf"


def _store_original(directory: Path, sha256: str, data: bytes) -> None:
    """Write atomically (temp file, then rename) so a crash never leaves a partial PDF."""
    target = original_path(directory, sha256)
    if target.exists():
        return
    tmp = directory / f".{sha256}.{os.getpid()}.tmp"
    tmp.write_bytes(data)
    tmp.replace(target)


@router.post("", response_model=UploadOut, status_code=202)
async def upload_document(
    file: UploadFile, request: Request, response: Response, conn: Conn
) -> UploadOut:
    """Save the file and a job, then answer at once (202 Accepted = "queued, not done").

    The worker does the slow part. Poll `GET /documents/{id}` until status is ready/failed.
    """
    limit: int = request.app.state.max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"PDF is larger than {limit // (1024 * 1024)} MB")
    # Don't trust the client's Content-Type: check the PDF magic bytes (the spec allows
    # them anywhere in the first 1024 bytes).
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(415, "Only PDF files are accepted")

    sha256 = hashlib.sha256(data).hexdigest()
    filename = _safe_filename(file.filename)

    # The file goes to disk BEFORE the database rows, so a job never points at a missing
    # file. A crash in between leaves an unreferenced file, which is harmless.
    await asyncio.to_thread(_store_original, request.app.state.uploads_dir, sha256, data)

    doc_id = (
        await conn.execute(
            text(
                """
                INSERT INTO documents (filename, sha256) VALUES (:filename, :sha256)
                ON CONFLICT (sha256) DO NOTHING RETURNING id
                """
            ),
            {"filename": filename, "sha256": sha256},
        )
    ).scalar_one_or_none()
    if doc_id is not None:
        # Same transaction as the document row: both exist or neither does.
        await jobs.enqueue(conn, "ingest_pdf", {"document_id": doc_id})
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
        await jobs.enqueue(conn, "ingest_pdf", {"document_id": row.id})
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
            text("SELECT filename, sha256 FROM documents WHERE id = :id"), {"id": document_id}
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such document")
    path = original_path(request.app.state.uploads_dir, row.sha256)
    if not path.is_file():
        raise HTTPException(404, "The original file is missing from storage")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=row.filename,
        # inline = show it in the browser; attachment would force a download.
        content_disposition_type="inline",
        # Same bytes forever (the name IS the content hash), so the browser may cache it.
        headers={"Cache-Control": "private, max-age=86400"},
    )
