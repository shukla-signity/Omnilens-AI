"""Upload a PDF, turn it into embedded chunks, list what is stored (ADRs 0016, 0020)."""

import asyncio
import hashlib
import os
import time
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from pgvector import Vector
from pydantic import BaseModel
from sqlalchemy import text

from omnilens_api.db import Conn
from omnilens_api.embeddings import EMBEDDING_DIM, Embedder, get_embedder
from omnilens_api.ingest.chunking import chunk_pages
from omnilens_api.ingest.pdf import PdfError, extract_pages

router = APIRouter(prefix="/documents", tags=["documents"])

EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


class DocumentOut(BaseModel):
    id: int
    filename: str
    sha256: str
    page_count: int
    chunk_count: int


class IngestOut(DocumentOut):
    already_ingested: bool
    empty_pages: int  # pages with no extractable text (likely scans): invisible to search
    timings_ms: dict[str, float]


_FIND_BY_SHA = text(
    """
    SELECT d.id, d.filename, d.sha256, d.page_count,
           (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
    FROM documents d WHERE d.sha256 = :sha256
    """
)


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def _safe_filename(name: str | None) -> str:
    # Display only: files on disk are named by sha256, never by what the client sent.
    return Path((name or "upload.pdf").replace("\\", "/")).name[:255] or "upload.pdf"


def _store_original(directory: Path, sha256: str, data: bytes) -> None:
    """Write atomically (temp file, then rename) so a crash never leaves a partial PDF."""
    target = directory / f"{sha256}.pdf"
    if target.exists():
        return
    tmp = directory / f".{sha256}.{os.getpid()}.tmp"
    tmp.write_bytes(data)
    tmp.replace(target)


@router.post("", response_model=IngestOut, status_code=201)
async def upload_document(
    file: UploadFile,
    request: Request,
    response: Response,
    conn: Conn,
    embedder: EmbedderDep,
) -> IngestOut:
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

    # Same bytes uploaded before? Return the existing document, skip all the work.
    existing = (await conn.execute(_FIND_BY_SHA, {"sha256": sha256})).first()
    if existing:
        response.status_code = 200
        return IngestOut(**existing._mapping, already_ingested=True, empty_pages=0, timings_ms={})

    # CPU-bound work goes to worker threads so the event loop keeps serving requests.
    t = time.perf_counter()
    try:
        pages = await asyncio.to_thread(extract_pages, data)
    except PdfError as exc:
        raise HTTPException(422, str(exc)) from exc
    chunks = chunk_pages(pages)
    extract_ms = _ms(t)
    if not chunks:
        raise HTTPException(
            422, "No extractable text in this PDF (scanned pages need OCR, which comes in P2)"
        )

    t = time.perf_counter()
    vectors = await asyncio.to_thread(embedder.embed_passages, [c.content for c in chunks])
    embed_ms = _ms(t)
    if len(vectors) != len(chunks) or any(len(v) != EMBEDDING_DIM for v in vectors):
        raise HTTPException(500, "Embedder returned unexpected vectors")

    t = time.perf_counter()
    doc_id = (
        await conn.execute(
            text(
                """
                INSERT INTO documents (filename, sha256, page_count)
                VALUES (:filename, :sha256, :page_count)
                ON CONFLICT (sha256) DO NOTHING
                RETURNING id
                """
            ),
            {"filename": filename, "sha256": sha256, "page_count": len(pages)},
        )
    ).scalar_one_or_none()
    if doc_id is None:
        # Lost a race: an identical upload committed between our check and our insert.
        await conn.rollback()
        existing = (await conn.execute(_FIND_BY_SHA, {"sha256": sha256})).one()
        response.status_code = 200
        return IngestOut(**existing._mapping, already_ingested=True, empty_pages=0, timings_ms={})

    await conn.execute(
        text(
            """
            INSERT INTO chunks (document_id, page_number, chunk_index, content, embedding)
            VALUES (:document_id, :page_number, :chunk_index, :content,
                    CAST(:embedding AS vector))
            """
        ),
        [
            {
                "document_id": doc_id,
                "page_number": c.page_number,
                "chunk_index": c.chunk_index,
                "content": c.content,
                "embedding": Vector(v).to_text(),
            }
            for c, v in zip(chunks, vectors, strict=True)
        ],
    )
    await conn.commit()  # document and all its chunks become visible together, or not at all
    await asyncio.to_thread(_store_original, request.app.state.uploads_dir, sha256, data)
    store_ms = _ms(t)

    return IngestOut(
        id=doc_id,
        filename=filename,
        sha256=sha256,
        page_count=len(pages),
        chunk_count=len(chunks),
        already_ingested=False,
        empty_pages=sum(1 for p in pages if not p.text),
        timings_ms={"extract_chunk": extract_ms, "embed": embed_ms, "store": store_ms},
    )


@router.get("", response_model=list[DocumentOut])
async def list_documents(conn: Conn) -> list[DocumentOut]:
    rows = await conn.execute(
        text(
            """
            SELECT d.id, d.filename, d.sha256, d.page_count, count(c.id) AS chunk_count
            FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
            GROUP BY d.id ORDER BY d.id
            """
        )
    )
    return [DocumentOut(**r._mapping) for r in rows]
