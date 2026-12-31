"""Turn a stored document into searchable chunks. Runs inside the worker, never in a request.

This is the code that used to live in the upload endpoint (P1). Moving it here is what makes
the upload return immediately: the endpoint only saves the file and a job; this does the work.
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from pgvector import Vector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.embeddings import EMBEDDING_DIM, Embedder
from omnilens_api.ingest.chunking import chunk_hierarchical
from omnilens_api.ingest.incremental import (
    batches,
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
from omnilens_api.ingest.transcribe import MediaError, Piece, Segment, Transcriber
from omnilens_api.ingest.video import build_parents
from omnilens_api.ingest.vision import describe_blocks
from omnilens_api.llm.base import LLMProvider

log = logging.getLogger(__name__)

# Chunks embedded and inserted at a time. A very large document has tens of thousands, and
# all their vectors as Python lists at once would be hundreds of MB.
EMBED_BATCH = 1000
TRANSCRIPT_RUN = "transcript"  # ingest_runs.settings for a recording's saved pieces


class PermanentIngestError(Exception):
    """This input will fail the same way every time, so the job must not be retried."""


class IngestPaused(Exception):
    """Stopped on purpose between two batches of pages. What is done is saved; run again later."""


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


@dataclass
class SavedBatch:
    """A batch of pages that is parsed, with its figures already turned into text."""

    blocks: list[Block]
    described: int  # vision calls that worked
    vlm_failed: int  # and that did not; both count towards MAX_VLM_CALLS


async def _load_run(
    conn: AsyncConnection, document_id: int, settings: str
) -> tuple[list[str] | None, dict[tuple[int, int], SavedBatch]]:
    """Progress saved by an earlier, interrupted attempt: (page fingerprints, batches by
    (first, last) page). Progress made with other settings is of no use and is deleted."""
    await conn.execute(
        text("DELETE FROM ingest_runs WHERE document_id = :id AND settings <> :s"),
        {"id": document_id, "s": settings},
    )
    fingerprints = (
        await conn.execute(
            text("SELECT fingerprints FROM ingest_runs WHERE document_id = :id"),
            {"id": document_id},
        )
    ).scalar_one_or_none()
    rows = await conn.execute(
        text(
            "SELECT first_page, last_page, blocks, described, vlm_failed FROM ingest_slices"
            " WHERE document_id = :id"
        ),
        {"id": document_id},
    )
    saved = {
        (r.first_page, r.last_page): SavedBatch(
            [
                Block(**{**b, "bbox": tuple(b["bbox"]) if b["bbox"] else None})  # JSON has lists
                for b in r.blocks
            ],
            r.described,
            r.vlm_failed,
        )
        for r in rows
    }
    await conn.commit()
    return fingerprints, saved


async def _save_batch(
    conn: AsyncConnection, document_id: int, pages: list[int], batch: SavedBatch
) -> None:
    await conn.execute(
        text(
            """
            INSERT INTO ingest_slices
                (document_id, first_page, last_page, blocks, described, vlm_failed)
            VALUES (:id, :first, :last, CAST(:blocks AS jsonb), :described, :vlm_failed)
            ON CONFLICT (document_id, first_page) DO UPDATE SET
                last_page = excluded.last_page, blocks = excluded.blocks,
                described = excluded.described, vlm_failed = excluded.vlm_failed
            """
        ),
        {
            "id": document_id,
            "first": pages[0],
            "last": pages[-1],
            "blocks": json.dumps([asdict(b) for b in batch.blocks]),
            "described": batch.described,
            "vlm_failed": batch.vlm_failed,
        },
    )
    await conn.commit()


async def _delete_run(conn: AsyncConnection, document_id: int) -> None:
    """Forget the saved progress (its batches go with it). The caller commits."""
    await conn.execute(text("DELETE FROM ingest_runs WHERE document_id = :id"), {"id": document_id})


async def _insert_chunks(
    conn: AsyncConnection, embedder: Embedder, statement, rows: list[dict]
) -> float:
    """Embed (the rows that have no vector yet) and insert, one batch at a time, inside the
    caller's transaction. Returns the ms spent embedding."""
    embed_ms = 0.0
    for first in range(0, len(rows), EMBED_BATCH):
        batch = rows[first : first + EMBED_BATCH]
        new = [r["content"] for r in batch if r["embedding"] is None]
        t = time.perf_counter()
        vectors = await asyncio.to_thread(embedder.embed_passages, new) if new else []
        embed_ms += _ms(t)
        if len(vectors) != len(new) or any(len(v) != EMBEDDING_DIM for v in vectors):
            raise RuntimeError("Embedder returned unexpected vectors")  # transient: retry
        made = iter(vectors)
        await conn.execute(
            statement,
            [
                {**r, "embedding": Vector(next(made)).to_text()} if r["embedding"] is None else r
                for r in batch
            ],
        )
    return round(embed_ms, 1)


async def _load_pieces(
    conn: AsyncConnection, document_id: int
) -> tuple[list[Segment], float, str | None, int, bool]:
    """What an earlier attempt already transcribed: (segments, where it stopped, language,
    number of pieces, was that the end of the recording)."""
    rows = (
        await conn.execute(
            text(
                "SELECT s.blocks FROM ingest_slices s JOIN ingest_runs r USING (document_id)"
                " WHERE s.document_id = :id AND r.settings = :settings ORDER BY s.first_page"
            ),
            {"id": document_id, "settings": TRANSCRIPT_RUN},
        )
    ).all()
    await conn.commit()
    segments = [Segment(*g) for r in rows for g in r.blocks["segments"]]
    if not rows:
        return segments, 0.0, None, 0, False
    end = rows[-1].blocks
    return segments, end["end_s"], end["language"], len(rows), end["last"]


async def _save_piece(conn: AsyncConnection, document_id: int, number: int, piece: Piece) -> None:
    # The checkpoint tables of ADR 0039: a recording's "pages" are its numbered pieces.
    await conn.execute(
        text(
            "INSERT INTO ingest_runs (document_id, settings, fingerprints)"
            " VALUES (:id, :settings, '{}') ON CONFLICT (document_id) DO NOTHING"
        ),
        {"id": document_id, "settings": TRANSCRIPT_RUN},
    )
    blocks = {
        "end_s": piece.end_s,
        "language": piece.language,
        "last": piece.last,
        "segments": [[g.start_s, g.end_s, g.text] for g in piece.segments],
    }
    await conn.execute(
        text(
            "INSERT INTO ingest_slices"
            " (document_id, first_page, last_page, blocks, described, vlm_failed)"
            " VALUES (:id, :n, :n, CAST(:blocks AS jsonb), 0, 0)"
        ),
        {"id": document_id, "n": number, "blocks": json.dumps(blocks)},
    )
    await conn.commit()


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
    batch_pages: int = 20,
    should_pause: Callable[[], Awaitable[bool]] | None = None,
    on_batch_saved: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, float]:
    """Extract, chunk, embed and store one PDF. Safe to run twice (idempotent).

    Idempotent matters because a job can run again after a crash or a lease timeout: old
    chunks are deleted and the new ones inserted in ONE transaction, so a retry replaces
    the earlier attempt instead of duplicating it.

    Pages are parsed in batches of `batch_pages` and each finished batch is saved (ADR 0039).
    An attempt that is interrupted therefore continues from the last saved batch, and page
    images never pile up in RAM. Between batches `should_pause` may stop it: IngestPaused.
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
    settings = f"{type(parser).__name__} pages={batch_pages} vision={llm is not None}"
    fingerprints, saved = await _load_run(conn, document_id, settings)
    if fingerprints is None:
        try:
            fingerprints = await asyncio.to_thread(fingerprint_pages, data)
        except PdfError as exc:
            raise PermanentIngestError(str(exc)) from exc
        await conn.execute(
            text(
                "INSERT INTO ingest_runs (document_id, settings, fingerprints) VALUES (:d, :s, :f)"
            ),
            {"d": document_id, "s": settings, "f": fingerprints},
        )
        await conn.commit()
    previous = await _previous_pages(conn, doc.version_of)
    mapping = match_pages(fingerprints, [p.fingerprint for p in previous])
    old_heading = {p.page_number: p.heading_after for p in previous}
    todo = batches(changed_runs(mapping), batch_pages)
    page_numbers = list(range(1, len(fingerprints) + 1))
    fingerprint_ms = _ms(t)

    # 2. Parse ONLY the changed pages, one batch at a time, skipping batches already saved.
    #    Figures and scanned pages arrive as images: the vision model turns them into text
    #    right away, so what we keep (in RAM and in the database) is only text.
    extract_ms = vision_ms = 0.0
    blocks: list[Block] = []
    page_heading: dict[int, str | None] = {}
    described = vlm_failed = resumed = 0
    skipped = 0  # figures without a description: no model, or over the cap
    vision_error: str | None = None

    for i, pages in enumerate(todo):
        batch = saved.get((pages[0], pages[-1]))
        before = pages[0] - 1  # the page before the batch: reused, or in an earlier batch
        seed = None
        if before >= 1:
            old = mapping[before - 1]
            seed = old_heading.get(old) if old is not None else page_heading.get(before)
        if batch is not None:
            resumed += 1
        else:
            t = time.perf_counter()
            try:
                # Everything in one batch = parse the file as it is (no sub-PDF).
                part = (
                    data if pages == page_numbers else await asyncio.to_thread(sub_pdf, data, pages)
                )
                parsed = await asyncio.to_thread(parser.parse, part)
            except PdfError as exc:
                raise PermanentIngestError(str(exc)) from exc
            placed = (
                parsed.blocks if pages == page_numbers else place_run(parsed.blocks, pages, seed)
            )
            extract_ms += _ms(t)
            t = time.perf_counter()
            left = max(max_vlm_calls - described - vlm_failed, 0)  # the cap is per document
            placed, vision = await describe_blocks(placed, llm, left, raise_if_all_fail=False)
            vision_ms += _ms(t)
            batch = SavedBatch(placed, vision.described, vision.failed)
            skipped += vision.skipped_no_llm + vision.skipped_over_cap
            if vision.failed and not vision.described:
                # Maybe one bad figure, maybe the model is down: decided below, once we know
                # the other batches. Not saved, so that a retry asks the model again.
                vision_error = vision.last_error
            else:
                await _save_batch(conn, document_id, pages, batch)
                if on_batch_saved is not None:
                    await on_batch_saved()
                if i + 1 < len(todo) and should_pause is not None and await should_pause():
                    raise IngestPaused
        blocks += batch.blocks
        page_heading |= headings_after(batch.blocks, pages, seed)
        described += batch.described
        vlm_failed += batch.vlm_failed

    if vision_error is not None and not described:
        # Not one figure in the whole document worked: retry later instead of losing them all.
        raise RuntimeError(f"vision model failed on all {vlm_failed} image(s): {vision_error}")
    for number, old in enumerate(mapping, start=1):
        if old is not None:
            page_heading[number] = old_heading[old]

    hierarchy = await asyncio.to_thread(chunk_hierarchical, blocks)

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
            "embedding": None,  # computed batch by batch, just before the insert
        }
        for c in hierarchy.chunks
    ]
    reused = [(new, old) for new, old in enumerate(mapping, start=1) if old is not None]
    if reused:
        await _copy_pages(conn, doc.version_of, reused, parents, rows)
    if not rows:
        await _delete_run(conn, document_id)  # "reprocess" must really look again
        await conn.commit()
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
    embed_ms = await _insert_chunks(
        conn,
        embedder,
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
    await _delete_run(conn, document_id)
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
        "extract": round(extract_ms, 1),
        "vision": round(vision_ms, 1),
        "embed": embed_ms,
        "store": round(_ms(t) - embed_ms, 1),
    }
    log.info(
        "ingested document=%s pages=%s parsed_pages=%s reused_pages=%s chunks=%s tables=%s "
        "figures=%s scans=%s batches=%s resumed_batches=%s vision_calls=%s vision_failed=%s "
        "vision_skipped=%s timings_ms=%s",
        document_id,
        len(fingerprints),
        len(fingerprints) - len(reused),
        len(reused),
        len(rows),
        sum(1 for r in rows if r["kind"] == "table"),
        sum(1 for r in rows if r["kind"] == "figure"),
        sum(1 for r in rows if r["kind"] == "scan"),
        len(todo),
        resumed,
        described + vlm_failed,
        vlm_failed,
        skipped,
        timings,
    )
    return timings


async def ingest_video(
    conn: AsyncConnection,
    embedder: Embedder,
    transcriber: Transcriber,
    uploads: Path,
    document_id: int,
    should_pause: Callable[[], Awaitable[bool]] | None = None,
    on_piece_saved: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, float]:
    """Transcribe, window, embed and store one video. Idempotent, like `ingest_pdf`, and like
    it resumable: each finished piece of the recording is saved (ADR 0039).

    The slow part is Whisper. It runs in a thread, so the worker's heartbeat keeps renewing the
    job's lease meanwhile, however long the recording is.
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
    segments, duration_s, language, pieces, done = await _load_pieces(conn, document_id)
    if not done:
        remaining = transcriber.pieces(path, duration_s, language)
        try:
            while (piece := await asyncio.to_thread(next, remaining, None)) is not None:
                pieces += 1
                segments += piece.segments
                duration_s, language = piece.end_s, piece.language
                await _save_piece(conn, document_id, pieces, piece)
                if on_piece_saved is not None:
                    await on_piece_saved()
                if not piece.last and should_pause is not None and await should_pause():
                    raise IngestPaused
        except MediaError as exc:
            raise PermanentIngestError(str(exc)) from exc
    duration_s = round(duration_s, 2)
    transcribe_ms = _ms(t)

    if not segments:
        await _delete_run(conn, document_id)  # "reprocess" must really listen again
        await conn.commit()
        raise PermanentIngestError("No speech was found in this video")
    # Parents are cut where the subject changes: embed every sentence, find the valleys in
    # similarity between neighbours (ingest/topics.py), then build small children inside each.
    t = time.perf_counter()
    sentence_vectors = await asyncio.to_thread(embedder.embed_passages, [s.text for s in segments])
    topic_ms = _ms(t)
    groups = await asyncio.to_thread(topic_groups, segments, sentence_vectors)
    parents = build_parents(groups)
    chunks = [child for p in parents for child in p.children]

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
    embed_ms = await _insert_chunks(
        conn,
        embedder,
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
                "embedding": None,
            }
            for c, pid in zip(chunks, child_parent, strict=True)
        ],
    )
    await conn.execute(
        text("UPDATE documents SET duration_s = :d, status = 'ready', error = NULL WHERE id = :id"),
        {"id": document_id, "d": duration_s},
    )
    await _delete_run(conn, document_id)
    # A new version of a recording: chats move to it now (no page reuse for media, ADR 0036).
    await promote_version(conn, document_id, doc.version_of)
    await conn.commit()  # chunks and 'ready' become visible together, or not at all
    timings = {
        "transcribe": transcribe_ms,  # this attempt only, if it resumed
        "topics": topic_ms,
        "embed": embed_ms,
        "store": round(_ms(t) - embed_ms, 1),
    }
    log.info(
        "ingested video document=%s duration_s=%s segments=%s chunks=%s parents=%s language=%s "
        "realtime_factor=%.2f timings_ms=%s",
        document_id,
        duration_s,
        len(segments),
        len(chunks),
        len(parents),
        language,
        # >1 means slower than real time. This is the number ADR 0024 told us to measure.
        (transcribe_ms / 1000) / duration_s if duration_s else 0.0,
        timings,
    )
    return timings
