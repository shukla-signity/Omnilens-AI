"""Deleting a document removes it everywhere it is used, and nothing else."""

from fakes import FakeLLM
from helpers import upload, upload_and_ingest
from pdf_factory import make_pdf
from test_ask import parse_sse

REFUND = "Refund policy. Customers may return any item within 30 days for a full refund."
WARRANTY = "Warranty policy. Laptops carry a two year warranty against hardware faults."


def ids_by_name(client):
    return {d["filename"]: d["id"] for d in client.get("/documents").json()}


def test_delete_removes_rows_file_and_chat_links_but_keeps_the_chat(make_client, db, uploads):
    client = make_client(llm=FakeLLM(["Thirty days [page 1]."]))
    upload_and_ingest(client, make_pdf([REFUND]), "refunds.pdf")
    upload_and_ingest(client, make_pdf([WARRANTY]), "warranty.pdf")
    ids = ids_by_name(client)
    refunds, warranty = ids["refunds.pdf"], ids["warranty.pdf"]
    cid = client.post("/conversations", json={"document_ids": [refunds, warranty]}).json()["id"]
    client.post("/ask", json={"question": "refund days?", "conversation_id": cid})
    assert len(list(uploads.iterdir())) == 2

    assert client.delete(f"/documents/{refunds}").status_code == 204

    assert client.get(f"/documents/{refunds}").status_code == 404
    assert (
        db.execute("SELECT count(*) FROM chunks WHERE document_id = %s", (refunds,)).fetchone()[0]
        == 0
    )
    assert (
        db.execute("SELECT count(*) FROM parents WHERE document_id = %s", (refunds,)).fetchone()[0]
        == 0
    )
    assert len(list(uploads.iterdir())) == 1  # only warranty.pdf's file is left
    chat = client.get(f"/conversations/{cid}").json()
    assert chat["document_ids"] == [warranty]  # unlinked from the chat...
    assert len(chat["messages"]) == 2  # ...whose history stays, snapshot included
    assert "30 days" in chat["messages"][1]["sources"][0]["content"]

    # The chat now only finds the other document.
    events = parse_sse(
        client.post("/ask", json={"question": "refund 30 days", "conversation_id": cid}).text
    )
    assert {s["document_id"] for s in events[0][1]["sources"]} <= {warranty}


def test_deleting_a_queued_document_also_removes_its_job(client, db):
    doc = upload(client, make_pdf([REFUND]), "refunds.pdf").json()
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert client.delete(f"/documents/{doc['id']}").status_code == 204
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_a_document_being_processed_cannot_be_deleted(client, db):
    doc = upload(client, make_pdf([REFUND]), "refunds.pdf").json()
    db.execute("UPDATE documents SET status = 'processing'")
    resp = client.delete(f"/documents/{doc['id']}")
    assert resp.status_code == 409
    assert client.get(f"/documents/{doc['id']}").status_code == 200


def test_delete_unknown_document_is_404(client):
    assert client.delete("/documents/999").status_code == 404


def test_the_same_file_can_be_uploaded_again_after_delete(client):
    first = upload(client, make_pdf([REFUND]), "refunds.pdf").json()
    client.delete(f"/documents/{first['id']}")
    again = upload(client, make_pdf([REFUND]), "refunds.pdf")
    assert again.status_code == 202 and again.json()["already_uploaded"] is False
