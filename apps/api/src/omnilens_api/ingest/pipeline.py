"""Turn a stored document into searchable chunks. Runs inside the worker, never in a request.

This is the code that used to live in the upload endpoint (P1). Moving it here is what makes
the upload return immediately: the endpoint only saves the file and a job; this does the work.
"""

import asyncio
import json
import logging
import time
from pathlib import Path

from pgvector import Vector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.embeddings import EMBEDDING_DIM, Embedder
from omnilens_api.ingest.chunking import chunk_blocks
from omnilens_api.ingest.layout import PdfParser
from omnilens_api.ingest.pdf import PdfError
from omnilens_api.ingest.transcribe import MediaError, Transcriber
from omnilens_api.ingest.video import window_segments
from omnilens_api.ingest.vision import describe_blocks
from omnilens_api.llm.base import LLMProvider

log = logging.getLogger(__name__)


class PermanentIngestError(Exception):
    """This input will fail the same way every time, so the job must not be retried."""


_EXTENSIONS = {"pdf": "pdf", "video": "mp4"}


def original_path(uploads: Path, sha256: str, media_type: str = "pdf") -> Path:
    """Where the original file lives. Named by content hash, never by what the client sent."""
    return uploads / f"{sha256}.{_EXTENSIONS[media_type]}"


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def set_status(
    conn: AsyncConnection, document_id: int, status: str, error: str | None = None
) -> None:
    await conn.execute(
        text("UPDATE documents SET status = :status, error = :error WHERE id = :id"),
        {"id": document_id, "status": status, "error": error},
    )
    await conn.commit()


async def ingest_pdf(
    conn: AsyncConnection,
    embedder: Embedder,
    parser: PdfParser,
    uploads: Path,
    document_id: int,
    llm: LLMProvider | None = None,
    max_vlm_calls: int = 20,
) -> dict[str, float]:
    """Extract, chunk, embed and store one PDF. Safe to run twice (idempotent).

    Idempotent matters because a job can run again after a crash or a lease timeout: old
    chunks are deleted and the new ones inserted in ONE transaction, so a retry replaces
    the earlier attempt instead of duplicating it.
    Returns timings in ms. Raises PermanentIngestError when retrying cannot help.
    """
    doc = (
        await conn.execute(text("SELECT sha256 FROM documents WHERE id = :id"), {"id": document_id})
    ).first()
    if doc is None:
        raise PermanentIngestError(f"document {document_id} no longer exists")
    await set_status(conn, document_id, "processing")

    path = original_path(uploads, doc.sha256)
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError as exc:
        raise PermanentIngestError("original file is missing from the uploads volume") from exc

    t = time.perf_counter()
    try:
        # CPU-bound work goes to a thread so the worker's event loop stays responsive.
        parsed = await asyncio.to_thread(parser.parse, data)
    except PdfError as exc:
        raise PermanentIngestError(str(exc)) from exc
    extract_ms = _ms(t)

    # Figures and scanned pages arrive as images: the vision model turns them into text.
    t = time.perf_counter()
    blocks, vision = await describe_blocks(parsed.blocks, llm, max_vlm_calls)
    vision_ms = _ms(t)
    chunks = chunk_blocks(blocks)
    if not chunks:
        hint = "" if llm else " (no vision model configured: set GEMINI_API_KEY to read scans)"
        raise PermanentIngestError(f"No extractable text in this PDF{hint}")

    t = time.perf_counter()
    vectors = await asyncio.to_thread(embedder.embed_passages, [c.content for c in chunks])
    embed_ms = _ms(t)
    if len(vectors) != len(chunks) or any(len(v) != EMBEDDING_DIM for v in vectors):
        raise RuntimeError("Embedder returned unexpected vectors")  # transient: retry

    t = time.perf_counter()
    await conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": document_id})
    await conn.execute(
        text(
            """
            INSERT INTO chunks (document_id, page_number, chunk_index, content, kind, bbox,
                                embedding)
            VALUES (:document_id, :page_number, :chunk_index, :content, :kind,
                    CAST(:bbox AS jsonb), CAST(:embedding AS vector))
            """
        ),
        [
            {
                "document_id": document_id,
                "page_number": c.page_number,
                "chunk_index": c.chunk_index,
                "content": c.content,
                "kind": c.kind,
                "bbox": json.dumps(dict(zip("ltrb", c.bbox, strict=True))) if c.bbox else None,
                "embedding": Vector(v).to_text(),
            }
            for c, v in zip(chunks, vectors, strict=True)
        ],
    )
    await conn.execute(
        text(
            "UPDATE documents SET page_count = :pages, status = 'ready', error = NULL"
            " WHERE id = :id"
        ),
        {"id": document_id, "pages": parsed.page_count},
    )
    await conn.commit()  # chunks and 'ready' become visible together, or not at all
    timings = {"extract": extract_ms, "vision": vision_ms, "embed": embed_ms, "store": _ms(t)}
    log.info(
        "ingested document=%s pages=%s chunks=%s tables=%s figures=%s scans=%s "
        "pages_without_text=%s vision=%s timings_ms=%s",
        document_id,
        parsed.page_count,
        len(chunks),
        sum(1 for c in chunks if c.kind == "table"),
        sum(1 for c in chunks if c.kind == "figure"),
        sum(1 for c in chunks if c.kind == "scan"),
        parsed.page_count - len({c.page_number for c in chunks}),
        vision,
        timings,
    )
    return timings


async def ingest_video(
    conn: AsyncConnection,
    embedder: Embedder,
    transcriber: Transcriber,
    uploads: Path,
    document_id: int,
) -> dict[str, float]:
    """Transcribe, window, embed and store one video. Idempotent, like `ingest_pdf`.

    The slow part is Whisper (about as long as the video, on a laptop CPU). It runs in a
    thread; the job lease (worker.LEASE_TIMEOUT_S) must be longer than the longest video.
    """
    doc = (
        await conn.execute(text("SELECT sha256 FROM documents WHERE id = :id"), {"id": document_id})
    ).first()
    if doc is None:
        raise PermanentIngestError(f"document {document_id} no longer exists")
    await set_status(conn, document_id, "processing")

    path = original_path(uploads, doc.sha256, "video")
    if not path.is_file():
        raise PermanentIngestError("original file is missing from the uploads volume")

    t = time.perf_counter()
    try:
        transcript = await asyncio.to_thread(transcriber.transcribe, path)
    except MediaError as exc:
        raise PermanentIngestError(str(exc)) from exc
    transcribe_ms = _ms(t)

    chunks = window_segments(transcript.segments)
    if not chunks:
        raise PermanentIngestError("No speech was found in this video")

    t = time.perf_counter()
    vectors = await asyncio.to_thread(embedder.embed_passages, [c.content for c in chunks])
    embed_ms = _ms(t)
    if len(vectors) != len(chunks) or any(len(v) != EMBEDDING_DIM for v in vectors):
        raise RuntimeError("Embedder returned unexpected vectors")  # transient: retry

    t = time.perf_counter()
    await conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": document_id})
    await conn.execute(
        text(
            """
            INSERT INTO chunks (document_id, page_number, chunk_index, content, kind,
                                start_s, end_s, segments, embedding)
            VALUES (:document_id, NULL, :chunk_index, :content, 'transcript',
                    :start_s, :end_s, CAST(:segments AS jsonb), CAST(:embedding AS vector))
            """
        ),
        [
            {
                "document_id": document_id,
                "chunk_index": c.chunk_index,
                "content": c.content,
                "start_s": c.start_s,
                "end_s": c.end_s,
                # Compact keys: s = start, e = end, t = text (stored once per sentence).
                "segments": json.dumps(
                    [{"s": g.start_s, "e": g.end_s, "t": g.text} for g in c.segments]
                ),
                "embedding": Vector(v).to_text(),
            }
            for c, v in zip(chunks, vectors, strict=True)
        ],
    )
    await conn.execute(
        text("UPDATE documents SET duration_s = :d, status = 'ready', error = NULL WHERE id = :id"),
        {"id": document_id, "d": transcript.duration_s},
    )
    await conn.commit()  # chunks and 'ready' become visible together, or not at all
    timings = {"transcribe": transcribe_ms, "embed": embed_ms, "store": _ms(t)}
    log.info(
        "ingested video document=%s duration_s=%s segments=%s chunks=%s language=%s "
        "realtime_factor=%.2f timings_ms=%s",
        document_id,
        transcript.duration_s,
        len(transcript.segments),
        len(chunks),
        transcript.language,
        # >1 means slower than real time. This is the number ADR 0024 told us to measure.
        (transcribe_ms / 1000) / transcript.duration_s if transcript.duration_s else 0.0,
        timings,
    )
    return timings
