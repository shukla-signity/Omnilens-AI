"""Find the chunks closest in meaning to a question (ADR 0019)."""

from dataclasses import dataclass

from pgvector import Vector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

# How many candidates the HNSW graph search keeps while walking toward the query.
# Higher = better recall, slower. 40 is pgvector's default; written out so it is visible
# and can be tuned against the evals (step 7) instead of guessed.
EF_SEARCH = 40

_SELECT = """
    WITH nearest AS (
        SELECT id, document_id, page_number, chunk_index, content, kind, bbox,
               start_s, end_s, segments, embedding <=> CAST(:query AS vector) AS distance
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


async def search(
    conn: AsyncConnection,
    query_vector: list[float],
    k: int = 5,
    document_id: int | None = None,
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
    where = "WHERE document_id = :document_id" if document_id is not None else ""
    params: dict[str, object] = {"query": Vector(query_vector).to_text(), "k": k}
    if document_id is not None:
        params["document_id"] = document_id
    rows = await conn.execute(text(_SELECT.format(where=where)), params)  # noqa: S608
    return [
        Hit(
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
        )
        for r in rows
    ]
