"""Turn a stored document into searchable chunks. Runs inside the worker, never in a request.

This is the code that used to live in the upload endpoint (P1). Moving it here is what makes
the upload return immediately: the endpoint only saves the file and a job; this does the work.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from pgvector import Vector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.embeddings import EMBEDDING_DIM, Embedder
from omnilens_api.ingest.chunking import chunk_hierarchical
from omnilens_api.ingest.incremental import (
    changed_runs,
    fingerprint_pages,
    headings_after,
    match_pages,
    place_run,
    sub_pdf,
)
from omnilens_api.ingest.layout import Block, PdfParser
from omnilens_api.ingest.pdf import PdfError
from omnilens_api.ingest.topics import topic_groups
from omnilens_api.ingest.transcribe import MediaError, Transcriber
from omnilens_api.ingest.video import build_parents
from omnilens_api.ingest.vision import describe_blocks
from omnilens_api.llm.base import LLMProvider

log = logging.getLogger(__name__)


class PermanentIngestError(Exception):
    """This input will fail the same way every time, so the job must not be retried."""


# The extension is for humans browsing the volume; decoders read the content, not the name.
# (A WebM video is stored as .mp4 too: that keeps the paths of older uploads unchanged.)
_EXTENSIONS = {"pdf": "pdf", "video": "mp4", "audio": "audio"}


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


async def _replace_parents(
    conn: AsyncConnection, document_id: int, parents: list[dict]
) -> list[int]:
    """Delete this document's old chunks and parents, insert the new parents, return their ids.

    Parents go in first because each child row points at one. Chunks are deleted explicitly
    (not only through the parent's ON DELETE CASCADE) because tables and figures have no parent.
    The caller commits, so old and new never mix: a retry replaces the earlier attempt.
    """
    await conn.execute(text("DELETE FROM chunks WHERE document_id = :id"), {"id": document_id})
    await conn.execute(text("DELETE FROM parents WHERE document_id = :id"), {"id": document_id})
    ids: list[int] = []
    for p in parents:
        row = await conn.execute(
            text(
                """
                INSERT INTO parents (document_id, page_number, content, start_s, end_s, segments)
                VALUES (:document_id, :page_number, :content, :start_s, :end_s,
                        CAST(:segments AS jsonb))
                RETURNING id
                """
            ),
            {"document_id": document_id, **p},
        )
        ids.append(row.scalar_one())
    return ids


@dataclass(frozen=True)
class PageRow:
    page_number: int
    fingerprint: str
    heading_after: str | None


async def _previous_pages(conn: AsyncConnection, previous_id: int | None) -> list[PageRow]:
    """The previous version's page fingerprints, or [] when there is nothing to reuse: no
    previous version, it is not ready, or it was ingested before fingerprints existed."""
    if previous_id is None:
        return []
    rows = await conn.execute(
        text(
            "SELECT p.page_number, p.fingerprint, p.heading_after FROM pages p "
            "JOIN documents d ON d.id = p.document_id "
            "WHERE p.document_id = :id AND d.status = 'ready' ORDER BY p.page_number"
        ),
        {"id": previous_id},
    )
    return [PageRow(r.page_number, r.fingerprint, r.heading_after) for r in rows]


async def _copy_pages(
    conn: AsyncConnection,
    previous_id: int,
    reused: list[tuple[int, int]],
    parents: list[dict],
    rows: list[dict],
) -> None:
    """Append copies of the previous version's parents and chunks for the reused pages,
    renumbered to their new page. Vectors and figure descriptions are copied as they are:
    that is the whole saving. Chunks and parents never cross a page (ADR 0029/0030)."""
    new_pages_of: dict[int, list[int]] = {}
    for new, old in reused:
        new_pages_of.setdefault(old, []).append(new)  # an old page may be reused twice
    old_pages = sorted(new_pages_of)
    old_parents = (
        await conn.execute(
            text(
                "SELECT id, page_number, content FROM parents "
                "WHERE document_id = :id AND page_number = ANY(:pages) ORDER BY id"
            ),
            {"id": previous_id, "pages": old_pages},
        )
    ).all()
    old_chunks = (
        await conn.execute(
            text(
                "SELECT page_number, chunk_index, content, kind, bbox::text AS bbox, parent_id, "
                "embedding::text AS embedding FROM chunks "
                "WHERE document_id = :id AND page_number = ANY(:pages) ORDER BY chunk_index"
            ),
            {"id": previous_id, "pages": old_pages},
        )
    ).all()
    for old in old_pages:
        for new in new_pages_of[old]:
            parent_ix: dict[int, int] = {}
            for p in old_parents:
                if p.page_number == old:
                    parent_ix[p.id] = len(parents)
                    parents.append({"page_number": new, "content": p.content})
            for c in old_chunks:
                if c.page_number == old:
                    rows.append(
                        {
                            "page_number": new,
                            "order": c.chunk_index,
                            "content": c.content,
                            "kind": c.kind,
                            "bbox": c.bbox,
                            "parent_ix": parent_ix.get(c.parent_id),
                            "embedding": c.embedding,
                        }
                    )


async def _replace_page_rows(
    conn: AsyncConnection,
    document_id: int,
    fingerprints: list[str],
    heading: dict[int, str | None],
) -> None:
    await conn.execute(text("DELETE FROM pages WHERE document_id = :id"), {"id": document_id})
    if fingerprints:
        await conn.execute(
            text(
                "INSERT INTO pages (document_id, page_number, fingerprint, heading_after) "
                "VALUES (:d, :n, :f, :h)"
            ),
            [
                {"d": document_id, "n": n, "f": fp, "h": heading.get(n)}
                for n, fp in enumerate(fingerprints, start=1)
            ],
        )


async def promote_version(conn: AsyncConnection, document_id: int, previous_id: int | None) -> None:
    """Move every chat from the previous version to this one (ADR 0035). Called in the same
    transaction that marks this version ready, so a chat never has a moment with neither."""
    if previous_id is None:
        return
    await conn.execute(
        text(
            "INSERT INTO conversation_documents (conversation_id, document_id) "
            "SELECT conversation_id, :new FROM conversation_documents WHERE document_id = :old "
            "ON CONFLICT DO NOTHING"
        ),
        {"new": document_id, "old": previous_id},
    )
    await conn.execute(
        text("DELETE FROM conversation_documents WHERE document_id = :old"), {"old": previous_id}
    )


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
        await conn.execute(
            text("SELECT sha256, version_of FROM documents WHERE id = :id"), {"id": document_id}
        )
    ).first()
    if doc is None:
        raise PermanentIngestError(f"document {document_id} no longer exists")
    await set_status(conn, document_id, "processing")

    path = original_path(uploads, doc.sha256)
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except FileNotFoundError as exc:
        raise PermanentIngestError("original file is missing from the uploads volume") from exc

    # 1. Fingerprint every page (cheap: pypdf text) and match against the previous version.
    #    A first version has nothing to match, so every page is "changed" (ADR 0036).
    t = time.perf_counter()
    try:
        fingerprints = await asyncio.to_thread(fingerprint_pages, data)
    except PdfError as exc:
        raise PermanentIngestError(str(exc)) from exc
    previous = await _previous_pages(conn, doc.version_of)
    mapping = match_pages(fingerprints, [p.fingerprint for p in previous])
    old_heading = {p.page_number: p.heading_after for p in previous}
    runs = changed_runs(mapping)
    page_numbers = list(range(1, len(fingerprints) + 1))
    fingerprint_ms = _ms(t)

    # 2. Parse ONLY the changed pages. Nothing reused = parse the file as it is (no sub-PDF).
    t = time.perf_counter()
    blocks: list[Block] = []
    page_heading: dict[int, str | None] = {}
    try:
        if runs == [page_numbers]:
            parsed = await asyncio.to_thread(parser.parse, data)
            blocks = parsed.blocks
            page_heading = headings_after(blocks, page_numbers, None)
        else:
            for run in runs:
                before = run[0] - 1  # always a reused page (or none): runs are maximal
                seed = old_heading.get(mapping[before - 1]) if before >= 1 else None
                sub = await asyncio.to_thread(sub_pdf, data, run)
                parsed = await asyncio.to_thread(parser.parse, sub)
                run_blocks = place_run(parsed.blocks, run, seed)
                blocks += run_blocks
                page_heading |= headings_after(run_blocks, run, seed)
    except PdfError as exc:
        raise PermanentIngestError(str(exc)) from exc
    extract_ms = _ms(t)
    for number, old in enumerate(mapping, start=1):
        if old is not None:
            page_heading[number] = old_heading[old]

    # Figures and scanned pages arrive as images: the vision model turns them into text.
    # Only changed pages get here, so unchanged figures cost no vision call.
    t = time.perf_counter()
    blocks, vision = await describe_blocks(blocks, llm, max_vlm_calls)
    vision_ms = _ms(t)
    hierarchy = chunk_hierarchical(blocks)

    t = time.perf_counter()
    vectors = await asyncio.to_thread(
        embedder.embed_passages, [c.content for c in hierarchy.chunks]
    )
    embed_ms = _ms(t)
    if len(vectors) != len(hierarchy.chunks) or any(len(v) != EMBEDDING_DIM for v in vectors):
        raise RuntimeError("Embedder returned unexpected vectors")  # transient: retry

    # 3. One list of parents and chunks: freshly parsed ones, plus copies of the reused pages.
    parents = [{"page_number": p.page_number, "content": p.content} for p in hierarchy.parents]
    rows: list[dict] = [
        {
            "page_number": c.page_number,
            "order": c.chunk_index,
            "content": c.content,
            "kind": c.kind,
            "bbox": json.dumps(dict(zip("ltrb", c.bbox, strict=True))) if c.bbox else None,
            "parent_ix": c.parent_ix,
            "embedding": Vector(v).to_text(),
        }
        for c, v in zip(hierarchy.chunks, vectors, strict=True)
    ]
    reused = [(new, old) for new, old in enumerate(mapping, start=1) if old is not None]
    if reused:
        await _copy_pages(conn, doc.version_of, reused, parents, rows)
    if not rows:
        hint = "" if llm else " (no vision model configured: set GEMINI_API_KEY to read scans)"
        raise PermanentIngestError(f"No extractable text in this PDF{hint}")
    # chunk_index = reading order across the whole document: by page, then within the page.
    rows.sort(key=lambda r: (r["page_number"], r["order"]))

    t = time.perf_counter()
    parent_ids = await _replace_parents(
        conn,
        document_id,
        [{**p, "start_s": None, "end_s": None, "segments": None} for p in parents],
    )
    await conn.execute(
        text(
            """
            INSERT INTO chunks (document_id, page_number, chunk_index, content, kind, bbox,
                                parent_id, embedding)
            VALUES (:document_id, :page_number, :chunk_index, :content, :kind,
                    CAST(:bbox AS jsonb), :parent_id, CAST(:embedding AS vector))
            """
        ),
        [
            {
                "document_id": document_id,
                "page_number": r["page_number"],
                "chunk_index": i,
                "content": r["content"],
                "kind": r["kind"],
                "bbox": r["bbox"],
                "parent_id": parent_ids[r["parent_ix"]] if r["parent_ix"] is not None else None,
                "embedding": r["embedding"],
            }
            for i, r in enumerate(rows)
        ],
    )
    await _replace_page_rows(conn, document_id, fingerprints, page_heading)
    await conn.execute(
        text(
            "UPDATE documents SET page_count = :pages, status = 'ready', error = NULL"
            " WHERE id = :id"
        ),
        {"id": document_id, "pages": len(fingerprints)},
    )
    await promote_version(conn, document_id, doc.version_of)
    await conn.commit()  # chunks, 'ready' and the chat switch become visible together
    timings = {
        "fingerprint": fingerprint_ms,
        "extract": extract_ms,
        "vision": vision_ms,
        "embed": embed_ms,
        "store": _ms(t),
    }
    log.info(
        "ingested document=%s pages=%s parsed_pages=%s reused_pages=%s chunks=%s tables=%s "
        "figures=%s scans=%s vision=%s timings_ms=%s",
        document_id,
        len(fingerprints),
        len(fingerprints) - len(reused),
        len(reused),
        len(rows),
        sum(1 for r in rows if r["kind"] == "table"),
        sum(1 for r in rows if r["kind"] == "figure"),
        sum(1 for r in rows if r["kind"] == "scan"),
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
        await conn.execute(
            text("SELECT sha256, media_type, version_of FROM documents WHERE id = :id"),
            {"id": document_id},
        )
    ).first()
    if doc is None:
        raise PermanentIngestError(f"document {document_id} no longer exists")
    await set_status(conn, document_id, "processing")

    path = original_path(uploads, doc.sha256, doc.media_type)  # video or audio
    if not path.is_file():
        raise PermanentIngestError("original file is missing from the uploads volume")

    t = time.perf_counter()
    try:
        transcript = await asyncio.to_thread(transcriber.transcribe, path)
    except MediaError as exc:
        raise PermanentIngestError(str(exc)) from exc
    transcribe_ms = _ms(t)

    if not transcript.segments:
        raise PermanentIngestError("No speech was found in this video")
    # Parents are cut where the subject changes: embed every sentence, find the valleys in
    # similarity between neighbours (ingest/topics.py), then build small children inside each.
    t = time.perf_counter()
    sentence_vectors = await asyncio.to_thread(
        embedder.embed_passages, [s.text for s in transcript.segments]
    )
    topic_ms = _ms(t)
    parents = build_parents(topic_groups(transcript.segments, sentence_vectors))
    chunks = [child for p in parents for child in p.children]

    t = time.perf_counter()
    vectors = await asyncio.to_thread(embedder.embed_passages, [c.content for c in chunks])
    embed_ms = _ms(t)
    if len(vectors) != len(chunks) or any(len(v) != EMBEDDING_DIM for v in vectors):
        raise RuntimeError("Embedder returned unexpected vectors")  # transient: retry

    t = time.perf_counter()
    parent_ids = await _replace_parents(
        conn,
        document_id,
        [
            {
                "page_number": None,
                "content": p.content,
                "start_s": p.start_s,
                "end_s": p.end_s,
                "segments": json.dumps(
                    [{"s": g.start_s, "e": g.end_s, "t": g.text} for g in p.segments]
                ),
            }
            for p in parents
        ],
    )
    # Each child's parent: children are listed parent by parent, in the same order.
    child_parent = [pid for pid, p in zip(parent_ids, parents, strict=True) for _ in p.children]
    await conn.execute(
        text(
            """
            INSERT INTO chunks (document_id, page_number, chunk_index, content, kind,
                                start_s, end_s, segments, parent_id, embedding)
            VALUES (:document_id, NULL, :chunk_index, :content, 'transcript',
                    :start_s, :end_s, CAST(:segments AS jsonb), :parent_id,
                    CAST(:embedding AS vector))
            """
        ),
        [
            {
                "document_id": document_id,
                "parent_id": pid,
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
            for c, v, pid in zip(chunks, vectors, child_parent, strict=True)
        ],
    )
    await conn.execute(
        text("UPDATE documents SET duration_s = :d, status = 'ready', error = NULL WHERE id = :id"),
        {"id": document_id, "d": transcript.duration_s},
    )
    # A new version of a recording: chats move to it now (no page reuse for media, ADR 0036).
    await promote_version(conn, document_id, doc.version_of)
    await conn.commit()  # chunks and 'ready' become visible together, or not at all
    timings = {"transcribe": transcribe_ms, "topics": topic_ms, "embed": embed_ms, "store": _ms(t)}
    log.info(
        "ingested video document=%s duration_s=%s segments=%s chunks=%s parents=%s language=%s "
        "realtime_factor=%.2f timings_ms=%s",
        document_id,
        transcript.duration_s,
        len(transcript.segments),
        len(chunks),
        len(parents),
        transcript.language,
        # >1 means slower than real time. This is the number ADR 0024 told us to measure.
        (transcribe_ms / 1000) / transcript.duration_s if transcript.duration_s else 0.0,
        timings,
    )
    return timings
