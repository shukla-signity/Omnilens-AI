"""One user can never read, change or search another user's data (ADR 0037)."""

import pytest
from conftest import log_in
from fakes import FakeLLM
from helpers import upload, upload_and_ingest
from pdf_factory import make_pdf

SECRET = "The secret launch code is kumquat."  # noqa: S105


@pytest.fixture
def two_users(make_client):
    """(alice, bob): Alice owns one ready document in one chat. Bob owns nothing."""
    llm = FakeLLM()
    alice = make_client(llm=llm)
    doc = upload_and_ingest(alice, make_pdf([SECRET]), "secret.pdf").json()
    chat = alice.post("/conversations", json={"document_ids": [doc["id"]]}).json()
    bob = make_client(login=False, llm=llm)
    log_in(bob, "bob@example.com")
    return alice, bob, doc, chat


def test_bob_sees_empty_lists(two_users):
    _, bob, _, _ = two_users
    assert bob.get("/documents").json() == []
    assert bob.get("/conversations").json() == []


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/documents/{doc}"),
        ("GET", "/documents/{doc}/file"),
        ("GET", "/documents/{doc}/transcript"),
        ("DELETE", "/documents/{doc}"),
        ("POST", "/documents/{doc}/reprocess"),
        ("GET", "/conversations/{chat}"),
        ("DELETE", "/conversations/{chat}"),
        ("DELETE", "/conversations/{chat}/documents/{doc}"),
    ],
)
def test_bob_cannot_touch_alices_things(two_users, method, path):
    alice, bob, doc, chat = two_users
    resp = bob.request(method, path.format(doc=doc["id"], chat=chat["id"]))
    assert resp.status_code == 404
    mine = alice.get(f"/conversations/{chat['id']}").json()
    assert mine["document_ids"] == [doc["id"]]
    assert alice.get(f"/documents/{doc['id']}").json()["status"] == "ready"


def test_bob_cannot_rename_attach_to_or_upload_into_alices_chat(two_users):
    alice, bob, doc, chat = two_users
    url = f"/conversations/{chat['id']}"
    assert bob.patch(url, json={"title": "mine now"}).status_code == 404
    assert bob.post(f"{url}/documents", json={"document_ids": [doc["id"]]}).status_code == 404
    resp = bob.post(
        "/documents",
        files={"file": ("b.pdf", make_pdf(["bob"]), "application/pdf")},
        data={"conversation_id": str(chat["id"])},
    )
    assert resp.status_code == 404
    assert alice.get(url).json()["title"] == chat["title"]


def test_bob_cannot_pull_alices_document_into_his_own_chat(two_users):
    _, bob, doc, _ = two_users
    created = bob.post("/conversations", json={"document_ids": [doc["id"]]})
    assert created.status_code == 404
    mine = bob.post("/conversations", json={}).json()
    attach = bob.post(f"/conversations/{mine['id']}/documents", json={"document_ids": [doc["id"]]})
    assert attach.status_code == 404
    assert bob.get(f"/conversations/{mine['id']}").json()["document_ids"] == []


def test_bob_cannot_upload_a_new_version_of_alices_document(two_users):
    _, bob, doc, _ = two_users
    resp = bob.post(
        f"/documents/{doc['id']}/versions",
        files={"file": ("v2.pdf", make_pdf(["changed"]), "application/pdf")},
    )
    assert resp.status_code == 404


@pytest.mark.parametrize("mode", ["dense", "keyword", "hybrid", "rerank"])
def test_bobs_search_never_reaches_alices_text(two_users, mode):
    alice, bob, doc, _ = two_users
    params = {"q": SECRET, "mode": mode}
    assert alice.get("/search", params=params).json()["hits"]
    assert bob.get("/search", params=params).json()["hits"] == []
    assert bob.get("/search", params={**params, "document_id": doc["id"]}).status_code == 404


def test_bobs_questions_never_reach_alices_text(two_users):
    _, bob, doc, chat = two_users
    everything = bob.post("/ask", json={"question": SECRET})
    assert everything.status_code == 200
    assert "kumquat" not in everything.text
    assert bob.post("/ask", json={"question": "q", "document_id": doc["id"]}).status_code == 404
    assert (
        bob.post("/ask", json={"question": "q", "conversation_id": chat["id"]}).status_code == 404
    )


def test_the_same_file_is_a_separate_document_for_each_user(two_users, uploads):
    alice, bob, doc, _ = two_users
    resp = upload(bob, make_pdf([SECRET]), "bobs-copy.pdf")
    assert resp.status_code == 202
    theirs = resp.json()
    assert theirs["id"] != doc["id"]
    assert theirs["filename"] == "bobs-copy.pdf" and theirs["already_uploaded"] is False
    assert len(list(uploads.glob("*.pdf"))) == 1  # identical bytes, one file on disk

    # Deleting one owner's document leaves the other's file in place.
    assert bob.delete(f"/documents/{theirs['id']}").status_code == 204
    assert alice.get(f"/documents/{doc['id']}/file").status_code == 200
    assert alice.delete(f"/documents/{doc['id']}").status_code == 204
    assert list(uploads.glob("*.pdf")) == []  # the last owner is gone
