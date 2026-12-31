"""Debug endpoint: see exactly which chunks retrieval returns for a question."""

import asyncio
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from omnilens_api import conversations as chats
from omnilens_api.auth import CurrentUser
from omnilens_api.db import Conn
from omnilens_api.embeddings import Embedder, get_embedder
from omnilens_api.ingest.safe_text import db_safe
from omnilens_api.rerank import Reranker, get_reranker
from omnilens_api.retrieval import retrieve

router = APIRouter(tags=["search"])


class HitOut(BaseModel):
    chunk_id: int
    document_id: int
    filename: str
    page_number: int | None  # None for video transcript chunks
    chunk_index: int
    distance: float
    content: str
    kind: str
    bbox: dict[str, float] | None  # page fractions, top-left origin; None = location unknown
    start_s: float | None  # transcript chunks: seconds into the video
    end_s: float | None
    segments: list[dict] | None  # transcript chunks: one {s, e, t} per sentence
    rerank_score: float | None  # rerank mode only
    parent_id: int | None  # the parent whose text `content` holds (None: returned as it is)
    matched_start_s: float | None  # video: where the chunk that matched sits (content = parent)
    matched_end_s: float | None


class SearchOut(BaseModel):
    query: str
    k: int
    hits: list[HitOut]
    timings_ms: dict[str, float]


@router.get("/search", response_model=SearchOut)
async def search_chunks(
    conn: Conn,
    user: CurrentUser,
    embedder: Annotated[Embedder, Depends(get_embedder)],
    reranker: Annotated[Reranker, Depends(get_reranker)],
    q: Annotated[str, Query(min_length=1, max_length=1000, description="The question")],
    k: Annotated[int, Query(ge=1, le=20)] = 5,
    document_id: Annotated[int | None, Query(description="Restrict to one document")] = None,
    mode: Annotated[
        Literal["dense", "keyword", "hybrid", "rerank"], Query(description="How to find chunks")
    ] = "dense",
    expand: Annotated[
        bool, Query(description="Swap each matched chunk for its larger parent (small-to-big)")
    ] = True,
) -> SearchOut:
    if document_id is None:
        scope = await chats.user_document_ids(conn, user.id)
    elif await chats.owns_documents(conn, user.id, [document_id]):
        scope = document_id
    else:
        raise HTTPException(404, "No such document")

    t = time.perf_counter()
    q = db_safe(q).strip()  # NUL can't be stored or matched, and blank is no question
    if not q:
        raise HTTPException(422, "The question is empty")
    # Questions are embedded with the *query* method (bge adds an instruction prefix).
    vector = await asyncio.to_thread(embedder.embed_query, q)
    embed_ms = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    hits = await retrieve(
        conn, q, vector, k=k, document_id=scope, mode=mode, reranker=reranker, expand=expand
    )
    search_ms = round((time.perf_counter() - t) * 1000, 1)

    return SearchOut(
        query=q,
        k=k,
        hits=[HitOut(**{**h.__dict__, "distance": round(h.distance, 4)}) for h in hits],
        timings_ms={"embed_query": embed_ms, "search": search_ms},
    )
