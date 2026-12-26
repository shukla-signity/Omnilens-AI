"""Find the chunks closest in meaning to a question (ADR 0019)."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pgvector import Vector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.rerank import Reranker

# How many candidates the HNSW graph search keeps while walking toward the query.
# Higher = better recall, slower. 40 is pgvector's default; written out so it is visible
# and can be tuned against the evals (step 7) instead of guessed.
EF_SEARCH = 40

_SELECT = """
    WITH nearest AS (
        SELECT id, document_id, page_number, chunk_index, content, kind, bbox,
               start_s, end_s, segments, parent_id, embedding <=> CAST(:query AS vector) AS distance
        FROM chunks
        {where}
        ORDER BY embedding <=> CAST(:query AS vector)
        LIMIT :k
    )
    SELECT n.*, d.filename
    FROM nearest n JOIN documents d ON d.id = n.document_id
    ORDER BY n.distance
"""


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    document_id: int
    filename: str
    page_number: int | None  # None for video transcript chunks
    chunk_index: int
    content: str
    distance: float  # cosine distance: 0 = same direction, 1 = unrelated, 2 = opposite
    kind: str = "text"  # text | table | figure | scan | transcript
    # Where on the page the chunk came from: {"l","t","r","b"} as fractions of the page
    # (0..1, origin top-left), or None when the parser could not tell (pypdf baseline).
    bbox: dict[str, float] | None = None
    # Transcript chunks: where in the video this text was spoken, in seconds.
    start_s: float | None = None
    end_s: float | None = None
    # Transcript chunks: [{"s", "e", "t"}, ...], one entry per sentence with its own time.
    # None for PDFs and for videos processed before segments were stored.
    segments: list[dict] | None = None
    # Set only by rerank mode: the cross-encoder's score (higher = better answer).
    rerank_score: float | None = None
    # The parent this chunk belongs to (None for tables, figures, scans and older documents).
    parent_id: int | None = None
    # Set only after `expand_to_parents`: where the chunk that MATCHED the question sits. The
    # fields above then describe the parent (what the LLM reads); these keep the precise spot.
    matched_start_s: float | None = None
    matched_end_s: float | None = None


def _to_hit(r) -> Hit:
    return Hit(
        chunk_id=r.id,
        document_id=r.document_id,
        filename=r.filename,
        page_number=r.page_number,
        chunk_index=r.chunk_index,
        content=r.content,
        distance=float(r.distance),
        kind=r.kind,
        bbox=r.bbox,  # psycopg decodes jsonb into a dict for us
        start_s=r.start_s,
        end_s=r.end_s,
        segments=r.segments,  # jsonb -> list of dicts
        parent_id=r.parent_id,
    )


# Where a search may look: None = every document, an int = one document, a list = a chat's
# document set (P3.5). An EMPTY list means "nothing": a chat with no documents must not fall
# back to searching everything, or one chat would leak another chat's files.
Scope = int | Sequence[int] | None


def _scope_filter(column: str, scope: Scope) -> tuple[str, dict[str, object]]:
    """SQL condition + params restricting `column` to the scope ('' = no restriction)."""
    if scope is None:
        return "", {}
    if isinstance(scope, int):
        return f"{column} = :document_id", {"document_id": scope}
    return f"{column} = ANY(:document_ids)", {"document_ids": list(scope)}


async def search(
    conn: AsyncConnection,
    query_vector: list[float],
    k: int = 5,
    document_id: Scope = None,
) -> list[Hit]:
    """The k chunks nearest to `query_vector`, nearest first, optionally in one document."""
    # Settings last until the end of the current transaction only (the `true` argument),
    # so they cannot leak into other requests that share the pooled connection.
    #
    # iterative_scan matters whenever we filter: without it the index returns its ~40
    # globally nearest chunks and the WHERE clause then discards them, which can leave
    # zero results even though the document has matching chunks (seen with 3,000 chunks
    # in one document and a search restricted to another). With it, the index keeps
    # fetching candidates until the filter is satisfied. strict_order keeps exact ordering.
    await conn.execute(
        text(
            "SELECT set_config('hnsw.iterative_scan', 'strict_order', true), "
            "set_config('hnsw.ef_search', :ef, true)"
        ),
        {"ef": str(EF_SEARCH)},
    )
    condition, scope_params = _scope_filter("document_id", document_id)
    where = f"WHERE {condition}" if condition else ""
    params: dict[str, object] = {"query": Vector(query_vector).to_text(), "k": k, **scope_params}
    rows = await conn.execute(text(_SELECT.format(where=where)), params)  # noqa: S608
    return [_to_hit(r) for r in rows]


# Reciprocal Rank Fusion constant from the original paper (Cormack et al., 2009). It damps
# the gap between rank 1 and rank 2 so no single list can dominate the fused order.
RRF_K = 60


def fuse_rrf(rankings: list[list[Hit]], k: int = RRF_K, limit: int | None = None) -> list[Hit]:
    """Merge several ranked hit lists into one with Reciprocal Rank Fusion.

    Each chunk scores sum(1 / (k + rank)) over the lists it appears in (rank starts at 1).
    Only ranks are used, never the raw scores, because cosine distance and keyword rank
    live on different scales and cannot be added. A chunk found by both searches beats a
    chunk found by one. Ties keep the order of first appearance, so the result is stable.
    """
    scores: dict[int, float] = {}
    first_seen: dict[int, Hit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (k + rank)
            first_seen.setdefault(hit.chunk_id, hit)
    order = sorted(scores, key=lambda cid: -scores[cid])  # sorted() is stable
    fused = [first_seen[cid] for cid in order]
    return fused if limit is None else fused[:limit]


# Keyword search. `plainto_tsquery` turns the question into stemmed tokens joined by AND
# ("how many days to return" -> 'day' & 'return'); we swap & for | so a chunk matching ANY
# meaningful word qualifies, and ts_rank_cd orders them (more matches, closer together,
# rank higher). Chunks matching nothing are not returned. The cosine distance is still
# computed so every Hit carries a real distance, whichever search found it.
_KEYWORD_SELECT = """
    WITH q AS (
        SELECT replace(plainto_tsquery('english', :text)::text, '&', '|')::tsquery AS tsq
    ),
    matched AS (
        SELECT c.id, c.document_id, c.page_number, c.chunk_index, c.content, c.kind, c.bbox,
               c.start_s, c.end_s, c.segments, c.parent_id,
               c.embedding <=> CAST(:query AS vector) AS distance,
               ts_rank_cd(c.tsv, q.tsq) AS rank
        FROM chunks c, q
        WHERE c.tsv @@ q.tsq {and_where}
        ORDER BY rank DESC, c.id
        LIMIT :k
    )
    SELECT m.*, d.filename
    FROM matched m JOIN documents d ON d.id = m.document_id
    ORDER BY m.rank DESC, m.id
"""


async def search_keyword(
    conn: AsyncConnection,
    text_query: str,
    query_vector: list[float],
    k: int = 5,
    document_id: Scope = None,
) -> list[Hit]:
    """The k chunks sharing the most words with the question, best first (may be fewer)."""
    condition, scope_params = _scope_filter("c.document_id", document_id)
    and_where = f"AND {condition}" if condition else ""
    params: dict[str, object] = {
        "text": text_query,
        "query": Vector(query_vector).to_text(),
        "k": k,
        **scope_params,
    }
    rows = await conn.execute(text(_KEYWORD_SELECT.format(and_where=and_where)), params)  # noqa: S608
    return [_to_hit(r) for r in rows]


MODES = ("dense", "keyword", "hybrid", "rerank")

# Hybrid asks each search for this many candidates before fusing, so a chunk ranked 12th
# by one search can still win if the other search also likes it. Tune on the eval set.
HYBRID_CANDIDATES = 20


async def retrieve(
    conn: AsyncConnection,
    text_query: str,
    query_vector: list[float],
    k: int = 5,
    document_id: Scope = None,
    mode: str = "dense",
    reranker: Reranker | None = None,
    expand: bool = True,
) -> list[Hit]:
    """Top-k chunks by the chosen strategy, then (expand=True) each swapped for its parent.

    dense = meaning, keyword = words, hybrid = both fused with RRF,
    rerank = hybrid candidates re-scored by a cross-encoder.
    """
    hits = await _find(conn, text_query, query_vector, k, document_id, mode, reranker)
    return await expand_to_parents(conn, hits) if expand else hits


async def expand_to_parents(conn: AsyncConnection, hits: list[Hit]) -> list[Hit]:
    """Small-to-big: show the LLM the PARENT of every matched child.

    - Rank order is kept: a parent takes the rank of its best-ranked child.
    - Two children of one parent become ONE hit (the LLM must not read the same text twice).
    - A hit with no parent (table, figure, scan, an older document) passes through unchanged.
    - The hit keeps the child's id, distance, bbox and rerank score (the precise match and the
      highlight), but its text, page, times and sentences become the parent's.
    """
    ids = sorted({h.parent_id for h in hits if h.parent_id is not None})
    if not ids:
        return hits
    rows = await conn.execute(
        text(
            "SELECT id, page_number, content, start_s, end_s, segments"
            " FROM parents WHERE id = ANY(:ids)"
        ),
        {"ids": ids},
    )
    parents = {r.id: r for r in rows}
    out: list[Hit] = []
    seen: set[int] = set()
    for h in hits:
        if h.parent_id is None or h.parent_id not in parents:
            out.append(h)
            continue
        if h.parent_id in seen:
            continue
        seen.add(h.parent_id)
        p = parents[h.parent_id]
        out.append(
            replace(
                h,
                content=p.content,
                page_number=p.page_number,
                start_s=p.start_s,
                end_s=p.end_s,
                segments=p.segments,
                matched_start_s=h.start_s,
                matched_end_s=h.end_s,
            )
        )
    return out


async def _find(
    conn: AsyncConnection,
    text_query: str,
    query_vector: list[float],
    k: int,
    document_id: Scope,
    mode: str,
    reranker: Reranker | None,
) -> list[Hit]:
    if mode == "dense":
        return await search(conn, query_vector, k, document_id)
    if mode == "keyword":
        return await search_keyword(conn, text_query, query_vector, k, document_id)
    if mode == "hybrid":
        n = max(k, HYBRID_CANDIDATES)
        dense = await search(conn, query_vector, n, document_id)
        keyword = await search_keyword(conn, text_query, query_vector, n, document_id)
        return fuse_rrf([dense, keyword], limit=k)
    if mode == "rerank":
        if reranker is None:
            raise ValueError("rerank mode needs a reranker")
        n = max(k, HYBRID_CANDIDATES)
        dense = await search(conn, query_vector, n, document_id)
        keyword = await search_keyword(conn, text_query, query_vector, n, document_id)
        candidates = fuse_rrf([dense, keyword], limit=n)
        return await rerank_hits(reranker, text_query, candidates, k)
    raise ValueError(f"unknown retrieval mode: {mode!r}")


async def rerank_hits(reranker: Reranker, query: str, hits: list[Hit], k: int) -> list[Hit]:
    """Re-order `hits` by cross-encoder score and keep the best k (stable on ties)."""
    if not hits:
        return []
    # The model is CPU-bound and blocking: keep it off the event loop.
    scores = await asyncio.to_thread(reranker.score, query, [h.content for h in hits])
    ranked = sorted(zip(hits, scores, strict=True), key=lambda pair: -pair[1])
    return [replace(h, rerank_score=s) for h, s in ranked[:k]]
