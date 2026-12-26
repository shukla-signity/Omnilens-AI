"""Conversation storage: the data side of chats (P3.5, ADRs 0032-0033).

Kept out of the routes so /ask and /conversations share one implementation.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import bindparam

TITLE_CHARS = 60


def title_from(question: str) -> str:
    """A chat's automatic title: its first question, trimmed. No LLM call (free-tier quota)."""
    q = " ".join(question.split())
    return q if len(q) <= TITLE_CHARS else q[: TITLE_CHARS - 1].rstrip() + "…"


async def exists(conn: AsyncConnection, conversation_id: int, user_id: int) -> bool:
    """Is this chat there AND owned by this user?"""
    row = await conn.execute(
        text("SELECT 1 FROM conversations WHERE id = :id AND user_id = :u"),
        {"id": conversation_id, "u": user_id},
    )
    return row.first() is not None


async def owns_documents(conn: AsyncConnection, user_id: int, ids: Sequence[int]) -> bool:
    row = await conn.execute(
        text("SELECT count(*) FROM documents WHERE id = ANY(:ids) AND user_id = :u"),
        {"ids": list(ids), "u": user_id},
    )
    return row.scalar_one() == len(set(ids))


async def user_document_ids(conn: AsyncConnection, user_id: int) -> list[int]:
    """Everything this user may search when no chat or document narrows it."""
    rows = await conn.execute(
        text("SELECT id FROM documents WHERE user_id = :u ORDER BY id"), {"u": user_id}
    )
    return [r.id for r in rows]


async def document_ids(conn: AsyncConnection, conversation_id: int) -> list[int]:
    """The chat's document set: the only documents its questions may search."""
    rows = await conn.execute(
        text(
            "SELECT document_id FROM conversation_documents "
            "WHERE conversation_id = :id ORDER BY added_at, document_id"
        ),
        {"id": conversation_id},
    )
    return [r.document_id for r in rows]


async def attach(conn: AsyncConnection, conversation_id: int, ids: Sequence[int]) -> None:
    """Link documents to a chat; linking one twice is a no-op."""
    for doc_id in ids:
        await conn.execute(
            text(
                "INSERT INTO conversation_documents (conversation_id, document_id) "
                "VALUES (:c, :d) ON CONFLICT DO NOTHING"
            ),
            {"c": conversation_id, "d": doc_id},
        )


async def add_message(
    conn: AsyncConnection,
    conversation_id: int,
    role: str,
    content: str,
    *,
    condensed_query: str | None = None,
    sources: list[dict[str, Any]] | None = None,
) -> int:
    """Append one message, bump the chat's updated_at, return the message id."""
    stmt = text(
        "INSERT INTO messages (conversation_id, role, content, condensed_query, sources) "
        "VALUES (:c, :role, :content, :cq, :sources) RETURNING id"
    ).bindparams(bindparam("sources", type_=JSONB))
    row = await conn.execute(
        stmt,
        {
            "c": conversation_id,
            "role": role,
            "content": content,
            "cq": condensed_query,
            "sources": sources,
        },
    )
    await conn.execute(
        text("UPDATE conversations SET updated_at = now() WHERE id = :c"), {"c": conversation_id}
    )
    return row.scalar_one()


async def name_if_new(conn: AsyncConnection, conversation_id: int, question: str) -> None:
    """Give an untitled chat its first question as a title."""
    await conn.execute(
        text("UPDATE conversations SET title = :t WHERE id = :c AND title = 'New chat'"),
        {"t": title_from(question), "c": conversation_id},
    )
