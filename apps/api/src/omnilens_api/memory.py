"""Conversation memory and query condensation (P3.5, ADRs 0032-0033).

Two problems, two tools:

1. RETRIEVAL only sees the text it embeds. "And how does it compare?" has no subject, so its
   vector matches the wrong chunks. `condense` asks the LLM to rewrite the follow-up into a
   standalone question first; that rewrite is what we search with.
2. The ANSWER needs earlier turns ("shorter please", "as you said above"), but resending the
   whole chat every turn makes tokens grow without bound. `load` returns a bounded memory: the
   last N turns verbatim plus a rolling summary of everything older, which
   `update_summary` refreshes after each answer.
"""

import logging
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.llm.base import LLMProvider

log = logging.getLogger(__name__)

# An answer kept in memory is cut to this many characters: the next turn needs its gist,
# not every citation, and one long answer must not blow the token budget of every later turn.
MAX_TURN_CHARS = 1200
# A rewrite longer than this is not a rewrite (the model answered instead): fall back.
MAX_CONDENSED_CHARS = 500


@dataclass
class Turn:
    role: str  # "user" or "assistant"
    content: str


@dataclass
class Memory:
    summary: str = ""
    turns: list[Turn] = field(default_factory=list)  # oldest first, at most 2 * window

    @property
    def empty(self) -> bool:
        return not self.summary and not self.turns


def _clip(s: str) -> str:
    return s if len(s) <= MAX_TURN_CHARS else s[:MAX_TURN_CHARS].rstrip() + " […]"


def render(memory: Memory) -> str:
    """The memory as plain text for a prompt. Empty memory = empty string."""
    parts = []
    if memory.summary:
        parts.append(f"Summary of earlier conversation:\n{memory.summary}")
    if memory.turns:
        lines = [f"{t.role.capitalize()}: {_clip(t.content)}" for t in memory.turns]
        parts.append("Recent turns:\n" + "\n".join(lines))
    return "\n\n".join(parts)


# The messages of turns that got a whole answer. A failed or half-written answer, and the
# question it belonged to, are left out: the model must not treat them as things that were said.
ANSWERED = """
    SELECT id, role, content FROM (
        SELECT id, role, content, status,
               lead(role) OVER w AS next_role, lead(status) OVER w AS next_status
        FROM messages WHERE conversation_id = :c
        WINDOW w AS (ORDER BY id)
    ) m
    WHERE (role = 'assistant' AND status = 'complete')
       OR (role = 'user' AND next_role = 'assistant' AND next_status = 'complete')
"""


async def load(conn: AsyncConnection, conversation_id: int, window_turns: int) -> Memory:
    """Summary + the last `window_turns` question/answer pairs, oldest first."""
    summary = (
        await conn.execute(
            text("SELECT summary FROM conversations WHERE id = :c"), {"c": conversation_id}
        )
    ).scalar_one()
    rows = await conn.execute(
        text(
            f"SELECT role, content FROM ({ANSWERED} ORDER BY id DESC LIMIT :n) recent "  # noqa: S608
            "ORDER BY id"
        ),
        {"c": conversation_id, "n": 2 * window_turns},
    )
    return Memory(summary=summary, turns=[Turn(r.role, r.content) for r in rows])


CONDENSE_SYSTEM = """\
You rewrite the user's latest message into ONE standalone search query for a document search \
engine. Replace pronouns and references ("it", "that table", "the second one", "him") with \
what they refer to in the conversation. Keep names, numbers, dates and technical terms exactly. \
Do not answer the question, do not add facts that are not in the conversation, and do not \
explain. If the message is already standalone, return it unchanged. Output only the query.\
"""


async def _complete(llm: LLMProvider, system: str, user: str) -> str:
    return "".join([t async for t in llm.stream(system, user)]).strip()


async def condense(llm: LLMProvider, memory: Memory, question: str) -> str:
    """The question rewritten to stand alone. No LLM call when there is no history.

    Any failure (quota, network, a reply that is clearly not a query) falls back to the
    original question: a worse search beats no answer.
    """
    if memory.empty:
        return question
    prompt = f"{render(memory)}\n\nLatest message: {question}\n\nStandalone query:"
    try:
        out = await _complete(llm, CONDENSE_SYSTEM, prompt)
    except Exception:
        log.exception("query condensation failed; searching with the original question")
        return question
    out = out.strip().strip('"').strip()
    if not out or "\n" in out or len(out) > MAX_CONDENSED_CHARS:
        log.warning("unusable condensed query (%d chars); using the original", len(out))
        return question
    return out


SUMMARY_SYSTEM = """\
You maintain a running summary of a conversation between a user and an assistant that answers \
from documents. Merge the existing summary with the new turns into one updated summary of at \
most 120 words. Keep what later questions may refer to: the topics asked about, the documents, \
pages and times involved, and the key facts in the answers. Drop greetings and repetition. \
Output only the summary.\
"""


async def update_summary(engine, llm: LLMProvider, conversation_id: int, window_turns: int) -> bool:
    """Fold the turns that left the window into the rolling summary. True if it changed.

    Runs after the response has been sent. A failure is logged and changes nothing:
    `summary_through` stays put, so the next turn retries the same messages.
    """
    async with engine.connect() as conn:
        head = (
            await conn.execute(
                text("SELECT summary, summary_through FROM conversations WHERE id = :c"),
                {"c": conversation_id},
            )
        ).first()
        if head is None:  # deleted meanwhile
            return False
        # Messages older than the window and not yet in the summary.
        rows = (
            await conn.execute(
                text(
                    f"WITH answered AS ({ANSWERED}) "  # noqa: S608 - fixed SQL, values are bound
                    "SELECT id, role, content FROM answered "
                    "WHERE id > COALESCE(:through, 0) AND id < ALL ("
                    "  SELECT id FROM answered ORDER BY id DESC LIMIT :n"
                    ") ORDER BY id"
                ),
                {"c": conversation_id, "through": head.summary_through, "n": 2 * window_turns},
            )
        ).all()
    if not rows:
        return False

    old = Memory(summary=head.summary, turns=[Turn(r.role, r.content) for r in rows])
    try:
        summary = await _complete(llm, SUMMARY_SYSTEM, render(old))
    except Exception:
        log.exception("summary update failed for conversation %s; will retry", conversation_id)
        return False
    if not summary:
        return False
    async with engine.begin() as conn:
        # The WHERE guards against two overlapping updates: only move forward.
        await conn.execute(
            text(
                "UPDATE conversations SET summary = :s, summary_through = :t "
                "WHERE id = :c AND COALESCE(summary_through, 0) < :t"
            ),
            {"s": summary, "t": rows[-1].id, "c": conversation_id},
        )
    return True
