import hashlib

import pytest
from pdf_factory import make_pdf

PAGE1 = "Refund policy. Customers may return any item within 30 days for a full refund."
PAGE2 = "Shipping takes five business days within the country."


def upload(client, data: bytes, name: str = "doc.pdf", content_type="application/pdf"):
    return client.post("/documents", files={"file": (name, data, content_type)})


def test_upload_creates_document_and_chunks_with_correct_pages(client, db, uploads):
    pdf = make_pdf([PAGE1, PAGE2])
    resp = upload(client, pdf, "policies.pdf")

    assert resp.status_code == 201
    body = resp.json()
    assert body["filename"] == "policies.pdf"
    assert body["page_count"] == 2
    assert body["chunk_count"] == 2
    assert body["already_ingested"] is False
    assert body["empty_pages"] == 0
    assert body["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert set(body["timings_ms"]) == {"extract_chunk", "embed", "store"}

    rows = db.execute(
        "SELECT page_number, chunk_index, content, vector_dims(embedding) "
        "FROM chunks ORDER BY chunk_index"
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(1, 0), (2, 1)]
    assert "Refund policy" in rows[0][2]
    assert "Shipping" in rows[1][2]
    assert all(r[3] == 384 for r in rows)
    assert (uploads / f"{body['sha256']}.pdf").read_bytes() == pdf


def test_same_pdf_twice_is_stored_once(client, db):
    pdf = make_pdf([PAGE1])
    first = upload(client, pdf)
    second = upload(client, pdf, "renamed.pdf")

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["already_ingested"] is True
    assert second.json()["id"] == first.json()["id"]
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 1


def test_not_a_pdf_is_rejected_even_with_a_pdf_content_type(client, db):
    resp = upload(client, b"just some text, not a pdf", "fake.pdf", "application/pdf")
    assert resp.status_code == 415
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_corrupt_pdf_is_rejected(client, db):
    resp = upload(client, b"%PDF-1.4\nthis is not really a pdf")
    assert resp.status_code == 422
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_pdf_without_any_text_is_rejected_with_a_helpful_message(client, db):
    resp = upload(client, make_pdf(["", ""]))  # like a scan: pages exist, no text
    assert resp.status_code == 422
    assert "OCR" in resp.json()["detail"]
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_oversized_upload_is_rejected(make_client, db):
    client = make_client(max_upload_bytes=1000)
    resp = upload(client, make_pdf([PAGE1 * 20]))
    assert resp.status_code == 413
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_empty_pages_are_reported(client):
    resp = upload(client, make_pdf([PAGE1, "", PAGE2]))
    assert resp.status_code == 201
    assert resp.json()["page_count"] == 3
    assert resp.json()["empty_pages"] == 1


def test_malicious_filename_is_reduced_to_a_basename_and_never_used_as_a_path(client, uploads):
    resp = upload(client, make_pdf([PAGE1]), "../../etc/passwd.pdf")
    assert resp.json()["filename"] == "passwd.pdf"
    assert [p.name for p in uploads.iterdir()] == [f"{resp.json()['sha256']}.pdf"]


def test_failed_embedding_stores_nothing(make_client, db):
    class Broken:
        def embed_passages(self, texts):
            raise RuntimeError("model crashed")

        def embed_query(self, text):
            raise RuntimeError("model crashed")

    client = make_client(embedder=Broken())
    # The test client re-raises server errors (a real server would answer 500).
    with pytest.raises(RuntimeError, match="model crashed"):
        upload(client, make_pdf([PAGE1]))
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_list_documents_with_chunk_counts(client):
    upload(client, make_pdf([PAGE1, PAGE2]), "a.pdf")
    upload(client, make_pdf([PAGE2]), "b.pdf")
    docs = client.get("/documents").json()
    assert [(d["filename"], d["page_count"], d["chunk_count"]) for d in docs] == [
        ("a.pdf", 2, 2),
        ("b.pdf", 1, 1),
    ]


def test_list_is_empty_on_a_fresh_database(client):
    assert client.get("/documents").json() == []


def test_duplicate_upload_does_no_embedding_work(make_client):
    # The early duplicate check exists to skip the expensive part, not just to dedupe.
    from fakes import FakeEmbedder

    class Counting(FakeEmbedder):
        calls = 0

        def embed_passages(self, texts):
            Counting.calls += 1
            return super().embed_passages(texts)

    client = make_client(embedder=Counting())
    pdf = make_pdf([PAGE1])
    upload(client, pdf)
    upload(client, pdf)
    assert Counting.calls == 1


def test_database_failure_while_storing_chunks_leaves_no_orphan_document(make_client, db):
    # NaN is rejected by pgvector at INSERT time, i.e. after the documents row is written.
    class NaNEmbedder:
        def embed_passages(self, texts):
            return [[float("nan")] * 384 for _ in texts]

        def embed_query(self, text):
            return [float("nan")] * 384

    client = make_client(embedder=NaNEmbedder())
    with pytest.raises(Exception, match="(?i)nan"):
        upload(client, make_pdf([PAGE1]))
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0
