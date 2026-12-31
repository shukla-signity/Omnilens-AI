"""POST /ask: retrieve, build a grounded prompt, stream the LLM's answer as SSE (ADR 0017).

Server-Sent Events is plain HTTP with `Content-Type: text/event-stream`. The body is a
sequence of messages, each `event: <name>\\ndata: <json>\\n\\n`, flushed as they happen.
Events we send:  sources -> token (many) -> done     or     ... -> error
"""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from starlette.background import BackgroundTask
from starlette.types import Receive, Send
from starlette.types import Scope as ASGIScope

from omnilens_api import conversations as chats
from omnilens_api import memory as mem
from omnilens_api.auth import CurrentUser
from omnilens_api.config import memory_window_turns
from omnilens_api.db import Conn
from omnilens_api.embeddings import Embedder, get_embedder
from omnilens_api.ingest.safe_text import db_safe
from omnilens_api.llm.base import LLMProvider, RateLimited, get_llm
from omnilens_api.prompting import (
    EMPTY_CHAT_ANSWER,
    NO_DOCUMENTS_ANSWER,
    NO_MATCH_ANSWER,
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

    @field_validator("question", mode="before")
    @classmethod
    def _not_blank(cls, value: object) -> object:
        """Drop what Postgres can't store and the edges, so min_length refuses a blank one."""
        return db_safe(value).strip() if isinstance(value, str) else value


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


class _SettlingStream(StreamingResponse):
    """A stream that always runs `settle` when it ends, however it ends.

    A closed tab cancels the response, sometimes without ever closing the generator, so a
    `finally` inside the generator is not enough. The shield lets the database write finish
    although the request itself is being cancelled.
    """

    def __init__(self, *args, settle, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._settle = settle

    async def __call__(self, scope: ASGIScope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._settle()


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
    question_id: int | None = None
    answer_id: int | None = None  # the pending row this request must settle
    parts: list[str] = []
    sources: list[dict] = []
    settled = False

    async def finish(status: str, content: str) -> None:
        """Record how the answer ended. Only the first call counts.

        Uses its own connection: the request's one is back in the pool by now."""
        nonlocal settled
        if answer_id is None or settled:
            return
        async with request.app.state.engine.begin() as c:
            await chats.finish_answer(c, answer_id, status, content, sources)
        settled = True

    async def settle() -> None:
        """For every ending that did not already record one: error, closed tab, crash."""
        with contextlib.suppress(Exception):  # the database may be what failed
            await finish("partial" if parts else "failed", "".join(parts))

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
        turn = await chats.claim_turn(conn, cid, body.question)
        if turn is None:
            raise HTTPException(409, "Still answering the last question in this chat")
        question_id, answer_id = turn
        await chats.name_if_new(conn, cid, body.question)
        await conn.commit()  # the question is saved even if the LLM call fails later

    # Retrieval happens BEFORE the stream starts. If it fails, the client gets a normal
    # HTTP error instead of a half-open event stream.
    try:
        if cid is not None:
            memory = await mem.load(conn, cid, window)  # the pending turn is not in it
            if scope and not memory.empty:  # turn 1, or an empty chat: no rewrite, no LLM call
                search_query = await mem.condense(llm, memory, body.question)
                condense_ms = _ms(started)
            await chats.set_condensed_query(conn, question_id, search_query)
            await conn.commit()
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
        searchable = bool(hits) or await chats.has_chunks(conn, scope)
        # Give the connection back now. FastAPI would only do it after the whole stream, and a
        # few slow answers would then use up the pool.
        await conn.close()
    except BaseException:
        with anyio.CancelScope(shield=True):
            await conn.close()
            await settle()
        raise
    retrieve_ms = _ms(started)

    sources.extend(
        [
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
    )

    async def events() -> AsyncIterator[str]:
        yield _event("sources", {"sources": sources})
        if not hits:
            # Nothing to ground on: answer without spending an LLM call (free-tier quota).
            if cid is not None and scope == []:
                canned = EMPTY_CHAT_ANSWER
            else:
                canned = NO_MATCH_ANSWER if searchable else NO_DOCUMENTS_ANSWER
            yield _event("token", {"text": canned})
            await finish("complete", canned)
            yield _event(
                "done",
                {
                    "message_id": answer_id,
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
            if isinstance(exc, RateLimited):
                message = "The AI service's free limit is used up for now. Try again in a minute."
            elif getattr(exc, "code", None) == 404:
                message = "The language model was not found: check GEMINI_MODEL in .env."
            else:
                message = f"The language model call failed ({type(exc).__name__})."
            await settle()  # before telling the client, so a reload already sees it
            yield _event("error", {"message": message})
            return

        answer_text = "".join(parts)
        cited, invalid = check_citations(answer_text, hits)
        times, invalid_times = check_time_citations(answer_text, hits)
        await finish("complete", answer_text)
        yield _event(
            "done",
            {
                "message_id": answer_id,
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

    return _SettlingStream(
        events(),
        settle=settle,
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
