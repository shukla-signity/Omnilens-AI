"""Migration 0007: conversations, messages and per-chat document sets."""

import psycopg
import pytest


def _doc(db, sha="x"):
    return db.execute(
        "INSERT INTO documents (filename, sha256) VALUES ('a.pdf', %s) RETURNING id", (sha * 64,)
    ).fetchone()[0]


def _conv(db):
    return db.execute("INSERT INTO conversations DEFAULT VALUES RETURNING id").fetchone()[0]


def test_new_conversation_has_defaults(db):
    cid = _conv(db)
    title, summary, through = db.execute(
        "SELECT title, summary, summary_through FROM conversations WHERE id = %s", (cid,)
    ).fetchone()
    assert (title, summary, through) == ("New chat", "", None)


def test_message_role_is_checked(db):
    cid = _conv(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'system', 'x')",
            (cid,),
        )


def test_deleting_a_conversation_deletes_its_messages_and_links_but_not_documents(db):
    cid, doc = _conv(db), _doc(db)
    db.execute(
        "INSERT INTO messages (conversation_id, role, content) VALUES (%s, 'user', 'hi')", (cid,)
    )
    db.execute("INSERT INTO conversation_documents VALUES (%s, %s)", (cid, doc))
    db.execute("DELETE FROM conversations WHERE id = %s", (cid,))
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM conversation_documents").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1


def test_deleting_a_document_unlinks_it_and_keeps_the_conversation(db):
    cid, doc = _conv(db), _doc(db)
    db.execute("INSERT INTO conversation_documents VALUES (%s, %s)", (cid, doc))
    db.execute("DELETE FROM documents WHERE id = %s", (doc,))
    assert db.execute("SELECT count(*) FROM conversation_documents").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM conversations").fetchone()[0] == 1


def test_a_document_is_linked_to_a_chat_only_once(db):
    cid, doc = _conv(db), _doc(db)
    db.execute("INSERT INTO conversation_documents VALUES (%s, %s)", (cid, doc))
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.execute("INSERT INTO conversation_documents VALUES (%s, %s)", (cid, doc))


def test_sources_snapshot_round_trips_as_json(db):
    cid = _conv(db)
    db.execute(
        "INSERT INTO messages (conversation_id, role, content, sources) "
        "VALUES (%s, 'assistant', 'a', %s)",
        (cid, psycopg.types.json.Jsonb([{"chunk_id": 7, "page_number": 2, "content": "t"}])),
    )
    (sources,) = db.execute("SELECT sources FROM messages").fetchone()
    assert sources == [{"chunk_id": 7, "page_number": 2, "content": "t"}]
