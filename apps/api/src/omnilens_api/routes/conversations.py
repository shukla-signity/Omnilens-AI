"""/conversations: chats that remember their history and own a set of documents (P3.5).

A conversation is a workspace. /ask with a `conversation_id` searches only the documents
attached here, so one chat can never cite another chat's files.
"""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from omnilens_api import conversations as store
from omnilens_api.db import Conn

router = APIRouter(prefix="/conversations", tags=["conversations"])


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    document_ids: list[int] = Field(default_factory=list)


class ConversationPatch(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class AttachIn(BaseModel):
    document_ids: list[int] = Field(min_length=1)


class ConversationOut(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    document_ids: list[int]
    message_count: int


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    condensed_query: str | None
    sources: list[dict[str, Any]] | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


_LIST = """
    SELECT c.id, c.title, c.created_at, c.updated_at,
           COALESCE(ARRAY(SELECT cd.document_id FROM conversation_documents cd
                          WHERE cd.conversation_id = c.id
                          ORDER BY cd.added_at, cd.document_id), '{{}}') AS document_ids,
           (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
    FROM conversations c
    {where}
    ORDER BY c.updated_at DESC, c.id DESC
"""


async def _one(conn: Conn, conversation_id: int) -> ConversationOut:
    rows = await conn.execute(text(_LIST.format(where="WHERE c.id = :id")), {"id": conversation_id})
    row = rows.mappings().first()
    if row is None:
        raise HTTPException(404, "No such conversation")
    return ConversationOut(**row)


async def _attach_checked(conn: Conn, conversation_id: int, ids: list[int]) -> None:
    try:
        await store.attach(conn, conversation_id, ids)
    except IntegrityError:
        await conn.rollback()
        raise HTTPException(404, "No such document") from None


@router.post("", response_model=ConversationOut, status_code=201)
async def create(body: ConversationIn, conn: Conn) -> ConversationOut:
    row = await conn.execute(
        text("INSERT INTO conversations (title) VALUES (:t) RETURNING id"),
        {"t": body.title or "New chat"},
    )
    cid = row.scalar_one()
    await _attach_checked(conn, cid, body.document_ids)
    await conn.commit()
    return await _one(conn, cid)


@router.get("", response_model=list[ConversationOut])
async def list_all(conn: Conn) -> list[ConversationOut]:
    rows = await conn.execute(text(_LIST.format(where="")))
    return [ConversationOut(**r) for r in rows.mappings()]


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get(conversation_id: int, conn: Conn) -> ConversationDetail:
    head = await _one(conn, conversation_id)
    rows = await conn.execute(
        text(
            "SELECT id, role, content, condensed_query, sources, created_at FROM messages "
            "WHERE conversation_id = :id ORDER BY id"
        ),
        {"id": conversation_id},
    )
    return ConversationDetail(
        **head.model_dump(), messages=[MessageOut(**r) for r in rows.mappings()]
    )


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def rename(conversation_id: int, body: ConversationPatch, conn: Conn) -> ConversationOut:
    await conn.execute(
        text("UPDATE conversations SET title = :t WHERE id = :id"),
        {"t": body.title, "id": conversation_id},
    )
    await conn.commit()
    return await _one(conn, conversation_id)


@router.delete("/{conversation_id}", status_code=204)
async def delete(conversation_id: int, conn: Conn) -> Response:
    """Delete the chat and its messages. Its documents stay: other chats may use them."""
    rows = await conn.execute(
        text("DELETE FROM conversations WHERE id = :id RETURNING id"), {"id": conversation_id}
    )
    if rows.first() is None:
        raise HTTPException(404, "No such conversation")
    await conn.commit()
    return Response(status_code=204)


@router.post("/{conversation_id}/documents", response_model=ConversationOut)
async def attach(conversation_id: int, body: AttachIn, conn: Conn) -> ConversationOut:
    if not await store.exists(conn, conversation_id):
        raise HTTPException(404, "No such conversation")
    await _attach_checked(conn, conversation_id, body.document_ids)
    await conn.commit()
    return await _one(conn, conversation_id)


@router.delete("/{conversation_id}/documents/{document_id}", response_model=ConversationOut)
async def detach(conversation_id: int, document_id: int, conn: Conn) -> ConversationOut:
    await conn.execute(
        text("DELETE FROM conversation_documents WHERE conversation_id = :c AND document_id = :d"),
        {"c": conversation_id, "d": document_id},
    )
    await conn.commit()
    return await _one(conn, conversation_id)
