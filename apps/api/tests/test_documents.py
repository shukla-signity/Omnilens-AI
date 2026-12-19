"""Upload endpoint: validation, queueing, dedupe, status. The slow work is in test_worker.py."""

import hashlib

from helpers import ingest_pending, upload
from pdf_factory import make_pdf

PAGE1 = "Refund policy. Customers may return any item within 30 days for a full refund."
PAGE2 = "Shipping takes five business days within the country."


def test_upload_answers_202_and_queues_a_job(client, db, uploads):
    pdf = make_pdf([PAGE1, PAGE2])
    resp = upload(client, pdf, "policies.pdf")

    assert resp.status_code == 202
    body = resp.json()
    assert body["filename"] == "policies.pdf"
    assert body["status"] == "queued"
    assert body["page_count"] is None and body["chunk_count"] == 0  # nothing processed yet
    assert body["already_uploaded"] is False
    assert body["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert (uploads / f"{body['sha256']}.pdf").read_bytes() == pdf
    kind, payload, status = db.execute("SELECT kind, payload, status FROM jobs").fetchone()
    assert (kind, payload, status) == ("ingest_pdf", {"document_id": body["id"]}, "queued")
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0


def test_status_goes_queued_to_ready_after_the_worker_runs(client):
    doc_id = upload(client, make_pdf([PAGE1, PAGE2])).json()["id"]
    assert client.get(f"/documents/{doc_id}").json()["status"] == "queued"

    ingest_pending(client)
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["page_count"], doc["chunk_count"]) == ("ready", 2, 2)


def test_unknown_document_is_404(client):
    assert client.get("/documents/999").status_code == 404


def test_same_pdf_twice_is_one_document_and_one_job(client, db):
    pdf = make_pdf([PAGE1])
    first = upload(client, pdf)
    second = upload(client, pdf, "renamed.pdf")

    assert (first.status_code, second.status_code) == (202, 200)
    assert second.json()["already_uploaded"] is True
    assert second.json()["id"] == first.json()["id"]
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_reuploading_a_failed_document_retries_it(client, db):
    pdf = make_pdf([""])  # no text: the worker fails it permanently
    doc_id = upload(client, pdf).json()["id"]
    ingest_pending(client)
    assert client.get(f"/documents/{doc_id}").json()["status"] == "failed"

    again = upload(client, pdf)
    assert (again.status_code, again.json()["status"]) == (202, "queued")
    assert again.json()["error"] is None
    assert db.execute("SELECT count(*) FROM jobs WHERE status = 'queued'").fetchone()[0] == 1


def test_not_a_pdf_is_rejected_even_with_a_pdf_content_type(client, db):
    resp = upload(client, b"just some text, not a pdf", "fake.pdf", "application/pdf")
    assert resp.status_code == 415
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_corrupt_pdf_is_accepted_then_fails_in_the_worker_with_a_reason(client):
    # The endpoint no longer parses PDFs (that is the worker's job), so it only checks magic bytes.
    doc_id = upload(client, b"%PDF-1.4\nthis is not really a pdf").json()["id"]
    ingest_pending(client)
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed" and doc["error"]


def test_pdf_without_any_text_fails_with_a_helpful_message(client):
    doc_id = upload(client, make_pdf(["", ""])).json()["id"]  # like a scan
    ingest_pending(client)
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed"
    assert "No extractable text" in doc["error"]


def test_oversized_upload_is_rejected(make_client, db):
    client = make_client(max_upload_bytes=1000)
    resp = upload(client, make_pdf([PAGE1 * 20]))
    assert resp.status_code == 413
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_malicious_filename_is_reduced_to_a_basename_and_never_used_as_a_path(client, uploads):
    resp = upload(client, make_pdf([PAGE1]), "../../etc/passwd.pdf")
    assert resp.json()["filename"] == "passwd.pdf"
    assert [p.name for p in uploads.iterdir()] == [f"{resp.json()['sha256']}.pdf"]


def test_list_documents_with_status_and_chunk_counts(client):
    upload(client, make_pdf([PAGE1, PAGE2]), "a.pdf")
    upload(client, make_pdf([PAGE2]), "b.pdf")
    before = client.get("/documents").json()
    assert [(d["filename"], d["status"], d["chunk_count"]) for d in before] == [
        ("a.pdf", "queued", 0),
        ("b.pdf", "queued", 0),
    ]
    ingest_pending(client)
    after = client.get("/documents").json()
    assert [(d["page_count"], d["chunk_count"], d["status"]) for d in after] == [
        (2, 2, "ready"),
        (1, 1, "ready"),
    ]


def test_list_is_empty_on_a_fresh_database(client):
    assert client.get("/documents").json() == []


def test_file_endpoint_serves_the_original_pdf_inline(client):
    data = make_pdf(["Hello viewer."])
    doc_id = upload(client, data, "report.pdf").json()["id"]
    resp = client.get(f"/documents/{doc_id}/file")
    assert resp.status_code == 200
    assert resp.content == data
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["content-disposition"].startswith("inline")
    assert "report.pdf" in resp.headers["content-disposition"]
    assert resp.headers["accept-ranges"] == "bytes"


def test_file_endpoint_answers_range_requests_with_206(client):
    # pdf.js (and later the video player) ask for byte ranges instead of the whole file.
    data = make_pdf(["Hello viewer."])
    doc_id = upload(client, data, "report.pdf").json()["id"]
    resp = client.get(f"/documents/{doc_id}/file", headers={"Range": "bytes=0-9"})
    assert resp.status_code == 206
    assert resp.content == data[:10]
    assert resp.headers["content-range"] == f"bytes 0-9/{len(data)}"


def test_file_endpoint_404s(client, uploads):
    assert client.get("/documents/999/file").status_code == 404
    doc_id = upload(client, make_pdf(["x"]), "gone.pdf").json()["id"]
    for f in uploads.iterdir():
        f.unlink()
    resp = client.get(f"/documents/{doc_id}/file")
    assert resp.status_code == 404
    assert "missing" in resp.json()["detail"]
