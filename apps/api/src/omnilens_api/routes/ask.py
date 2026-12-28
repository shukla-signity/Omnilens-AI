"""POST /ask: retrieve, build a grounded prompt, stream the LLM's answer as SSE (ADR 0017).

Server-Sent Events is plain HTTP with `Content-Type: text/event-stream`. The body is a
sequence of messages, each `event: <name>\\ndata: <json>\\n\\n`, flushed as they happen.
Events we send:  sources -> token (many) -> done     or     ... -> error
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from omnilens_api import conversations as chats
from omnilens_api import memory as mem
from omnilens_api.auth import CurrentUser
from omnilens_api.config import memory_window_turns
from omnilens_api.db import Conn
from omnilens_api.embeddings import Embedder, get_embedder
from omnilens_api.llm.base import LLMProvider, get_llm
from omnilens_api.prompting import (
    EMPTY_CHAT_ANSWER,
    NO_DOCUMENTS_ANSWER,
    SYSTEM_PROMPT,
    build_user_prompt,
    check_citations,
    check_time_citations,
)
from omnilens_api.rerank import Reranker, get_reranker
from omnilens_api.retrieval import Scope, retrieve

router = APIRouter(tags=["ask"])
log = logging.getLogger(__name__)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=5, ge=1, le=20)
    document_id: int | None = None
    mode: Literal["dense", "keyword", "hybrid", "rerank"] = "dense"
    expand: bool = True  # read each matched chunk's larger parent (small-to-big)
    # P3.5: ask inside a chat. The chat's documents become the search scope and both the
    # question and the answer are saved to its history. Without it, /ask works as before.
    conversation_id: int | None = None


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


@router.post("/ask")
async def ask(
    body: AskIn,
    conn: Conn,
    user: CurrentUser,
    embedder: Annotated[Embedder, Depends(get_embedder)],
    llm: Annotated[LLMProvider, Depends(get_llm)],
    reranker: Annotated[Reranker, Depends(get_reranker)],
    request: Request,
) -> StreamingResponse:
    started = time.perf_counter()

    scope: Scope
    cid = body.conversation_id
    window = memory_window_turns()
    memory = mem.Memory()
    search_query = body.question  # what gets embedded and keyword-matched
    condense_ms: float | None = None
    if cid is None:
        # "Everything" means everything of MINE: the scope is never left open (ADR 0037).
        if body.document_id is None:
            scope = await chats.user_document_ids(conn, user.id)
        elif await chats.owns_documents(conn, user.id, [body.document_id]):
            scope = body.document_id
        else:
            raise HTTPException(404, "No such document")
    else:
        if body.document_id is not None:
            raise HTTPException(422, "Use conversation_id or document_id, not both")
        if not await chats.exists(conn, cid, user.id):
            raise HTTPException(404, "No such conversation")
        # The workspace rule: only this chat's documents. An empty chat searches nothing.
        scope = await chats.document_ids(conn, cid)
        # Memory is read BEFORE this question is saved, so it holds only earlier turns.
        memory = await mem.load(conn, cid, window)
        if scope and not memory.empty:  # turn 1, or an empty chat: no rewrite, no LLM call
            search_query = await mem.condense(llm, memory, body.question)
            condense_ms = _ms(started)
        await chats.add_message(conn, cid, "user", body.question, condensed_query=search_query)
        await chats.name_if_new(conn, cid, body.question)
        await conn.commit()  # the question is saved even if the LLM call fails later

    # Retrieval happens BEFORE the stream starts. If it fails, the client gets a normal
    # HTTP error instead of a half-open event stream, and the DB connection is released
    # as soon as we have the chunks (the LLM call can take many seconds).
    vector = await asyncio.to_thread(embedder.embed_query, search_query)
    hits = await retrieve(
        conn,
        search_query,
        vector,
        k=body.k,
        document_id=scope,
        mode=body.mode,
        reranker=reranker,
        expand=body.expand,
    )
    retrieve_ms = _ms(started)

    sources = [
        {
            "n": i,
            "chunk_id": h.chunk_id,
            "document_id": h.document_id,
            "filename": h.filename,
            "page_number": h.page_number,
            "distance": round(h.distance, 4),
            "content": h.content,
            # The viewer uses these to open the page and outline the exact region.
            "kind": h.kind,
            "bbox": h.bbox,
            "start_s": h.start_s,
            "end_s": h.end_s,
            "segments": h.segments,
            "rerank_score": h.rerank_score,
            "parent_id": h.parent_id,
            "matched_start_s": h.matched_start_s,
            "matched_end_s": h.matched_end_s,
        }
        for i, h in enumerate(hits, start=1)
    ]

    async def save_answer(answer: str) -> int | None:
        """Store the answer with a snapshot of its sources. Runs after the stream, so it
        uses its own connection: the request's one may already be back in the pool."""
        if cid is None:
            return None
        async with request.app.state.engine.begin() as c:
            return await chats.add_message(c, cid, "assistant", answer, sources=sources)

    async def events() -> AsyncIterator[str]:
        yield _event("sources", {"sources": sources})
        if not hits:
            # Nothing to ground on: answer without spending an LLM call (free-tier quota).
            canned = EMPTY_CHAT_ANSWER if cid is not None and scope == [] else NO_DOCUMENTS_ANSWER
            yield _event("token", {"text": canned})
            message_id = await save_answer(canned)
            yield _event(
                "done",
                {
                    "message_id": message_id,
                    "cited_pages": [],
                    "invalid_citations": [],
                    "cited_times": [],
                    "invalid_times": [],
                    "condensed_query": search_query if cid is not None else None,
                    "timings_ms": {
                        "condense": condense_ms,
                        "retrieve": retrieve_ms,
                        "ttft": None,
                        "total": _ms(started),
                    },
                },
            )
            return

        parts: list[str] = []
        ttft_ms: float | None = None
        try:
            async for text in llm.stream(
                SYSTEM_PROMPT, build_user_prompt(body.question, hits, mem.render(memory))
            ):
                if ttft_ms is None:
                    ttft_ms = _ms(started)  # time to first token: what the user feels
                parts.append(text)
                yield _event("token", {"text": text})
        except Exception as exc:
            # Log the details server-side; send the client only a generic message, since
            # SDK errors can echo request details.
            log.exception("LLM stream failed")
            if getattr(exc, "code", None) == 404:
                message = "The language model was not found: check GEMINI_MODEL in .env."
            else:
                message = f"The language model call failed ({type(exc).__name__})."
            yield _event("error", {"message": message})
            return

        answer_text = "".join(parts)
        cited, invalid = check_citations(answer_text, hits)
        times, invalid_times = check_time_citations(answer_text, hits)
        message_id = await save_answer(answer_text)
        yield _event(
            "done",
            {
                "message_id": message_id,
                "cited_pages": cited,
                "invalid_citations": invalid,
                "cited_times": times,  # seconds into the video
                "invalid_times": invalid_times,
                "condensed_query": search_query if cid is not None else None,
                "timings_ms": {
                    "condense": condense_ms,
                    "retrieve": retrieve_ms,
                    "ttft": ttft_ms,
                    "total": _ms(started),
                },
            },
        )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # nginx honours this header: it turns proxy buffering off for this response
            # even if the location block forgot to (belt and braces with nginx.conf).
            "X-Accel-Buffering": "no",
        },
        # Runs after the last byte is sent: the user never waits for the summary call.
        background=(
            BackgroundTask(mem.update_summary, request.app.state.engine, llm, cid, window)
            if cid is not None
            else None
        ),
    )
