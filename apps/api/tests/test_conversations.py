"""P3.5 step 3: chats store their history and only search their own documents."""

import pytest
from fakes import FakeLLM
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf
from test_ask import parse_sse

REFUND = "Refund policy. Customers may return any item within 30 days for a full refund."
WARRANTY = "Warranty policy. Laptops carry a two year warranty against hardware faults."


@pytest.fixture
def two_docs(make_client):
    client = make_client(llm=FakeLLM(["An answer ", "[page 1]."]))
    upload(client, make_pdf([REFUND]), "refunds.pdf")
    upload(client, make_pdf([WARRANTY]), "warranty.pdf")
    ids = {d["filename"]: d["id"] for d in client.get("/documents").json()}
    return client, ids["refunds.pdf"], ids["warranty.pdf"]


def new_chat(client, *doc_ids, **extra):
    resp = client.post("/conversations", json={"document_ids": list(doc_ids), **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


def ask(client, cid, question, **extra):
    resp = client.post("/ask", json={"question": question, "conversation_id": cid, **extra})
    assert resp.status_code == 200, resp.text
    return parse_sse(resp.text)


def test_create_list_get_rename_delete(two_docs):
    client, refunds, _ = two_docs
    chat = new_chat(client, refunds)
    assert chat["title"] == "New chat" and chat["document_ids"] == [refunds]
    assert [c["id"] for c in client.get("/conversations").json()] == [chat["id"]]
    renamed = client.patch(f"/conversations/{chat['id']}", json={"title": "Refunds"}).json()
    assert renamed["title"] == "Refunds"
    assert client.delete(f"/conversations/{chat['id']}").status_code == 204
    assert client.get(f"/conversations/{chat['id']}").status_code == 404
    assert len(client.get("/documents").json()) == 2  # documents outlive the chat


def test_unknown_document_or_chat_is_404(two_docs):
    client, *_ = two_docs
    assert client.post("/conversations", json={"document_ids": [999]}).status_code == 404
    assert client.get("/conversations/999").status_code == 404
    resp = client.post("/ask", json={"question": "hi", "conversation_id": 999})
    assert resp.status_code == 404


def test_conversation_id_and_document_id_together_is_rejected(two_docs):
    client, refunds, _ = two_docs
    chat = new_chat(client, refunds)
    resp = client.post(
        "/ask", json={"question": "hi", "conversation_id": chat["id"], "document_id": refunds}
    )
    assert resp.status_code == 422


def test_turns_are_saved_in_order_with_a_source_snapshot(two_docs):
    client, refunds, _ = two_docs
    chat = new_chat(client, refunds)
    events = ask(client, chat["id"], "how many days to return an item for a refund")
    done = events[-1][1]
    assert events[-1][0] == "done" and done["message_id"]

    detail = client.get(f"/conversations/{chat['id']}").json()
    roles = [(m["role"], m["content"]) for m in detail["messages"]]
    assert roles == [
        ("user", "how many days to return an item for a refund"),
        ("assistant", "An answer [page 1]."),
    ]
    snapshot = detail["messages"][1]["sources"]
    assert snapshot and "30 days" in snapshot[0]["content"]
    # The first question names the chat.
    assert detail["title"] == "how many days to return an item for a refund"


def test_history_survives_a_new_client(two_docs, make_client):
    """'Refresh' = a brand-new client: the chat comes back from Postgres."""
    client, refunds, _ = two_docs
    chat = new_chat(client, refunds)
    ask(client, chat["id"], "refund window?")
    fresh = make_client(llm=FakeLLM(["x"]))
    assert len(fresh.get(f"/conversations/{chat['id']}").json()["messages"]) == 2


def test_no_scope_leak_between_chats(two_docs):
    """Chat A has the refunds PDF, chat B the warranty PDF: neither may cite the other."""
    client, refunds, warranty = two_docs
    a, b = new_chat(client, refunds), new_chat(client, warranty)
    for cid, own in ((a["id"], refunds), (b["id"], warranty)):
        # Ask about the OTHER chat's topic, the case where a leak would show.
        for q in ("two year warranty laptops hardware", "return item within 30 days refund"):
            sources = ask(client, cid, q, mode="hybrid")[0][1]["sources"]
            assert {s["document_id"] for s in sources} <= {own}


def test_a_chat_without_documents_searches_nothing(two_docs):
    client, *_ = two_docs
    chat = new_chat(client)
    events = ask(client, chat["id"], "refund window?")
    assert events[0][1]["sources"] == []
    # The canned answer is still saved, so the thread shows what the user saw.
    assert len(client.get(f"/conversations/{chat['id']}").json()["messages"]) == 2


def test_attach_and_detach_change_the_scope(two_docs):
    client, refunds, warranty = two_docs
    chat = new_chat(client, refunds)
    out = client.post(f"/conversations/{chat['id']}/documents", json={"document_ids": [warranty]})
    assert out.json()["document_ids"] == [refunds, warranty]
    sources = ask(client, chat["id"], "two year warranty laptops")[0][1]["sources"]
    assert warranty in {s["document_id"] for s in sources}

    client.delete(f"/conversations/{chat['id']}/documents/{warranty}")
    sources = ask(client, chat["id"], "two year warranty laptops")[0][1]["sources"]
    assert {s["document_id"] for s in sources} <= {refunds}


def test_ask_without_a_conversation_is_unchanged(two_docs):
    client, *_ = two_docs
    resp = client.post("/ask", json={"question": "refund window?"})
    assert resp.status_code == 200
    assert parse_sse(resp.text)[-1][1]["message_id"] is None
    assert client.get("/conversations").json() == []
