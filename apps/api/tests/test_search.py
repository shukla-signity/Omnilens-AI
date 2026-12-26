import pytest
from fakes import FakeEmbedder
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf

REFUND = "Refund policy. Customers may return any item within 30 days for a full refund."
SHIPPING = "Shipping takes five business days. Express shipping takes two business days."
SUPPORT = "Our support team answers email within one business day."


@pytest.fixture
def three_topics(client):
    resp = upload(client, make_pdf([REFUND, SHIPPING, SUPPORT]), "policies.pdf")
    assert resp.status_code == 202
    return resp.json()


def test_best_match_is_first_and_results_are_sorted_nearest_first(client, three_topics):
    body = client.get(
        "/search", params={"q": "how many days to return an item for a refund"}
    ).json()
    hits = body["hits"]
    assert hits[0]["page_number"] == 1
    assert hits[0]["filename"] == "policies.pdf"
    assert "Refund policy" in hits[0]["content"]
    distances = [h["distance"] for h in hits]
    assert distances == sorted(distances)
    assert set(body["timings_ms"]) == {"embed_query", "search"}


def test_other_topics_are_found_on_their_own_pages(client, three_topics):
    top = lambda q: client.get("/search", params={"q": q, "k": 1}).json()["hits"][0]["page_number"]  # noqa: E731
    assert top("express shipping business days") == 2
    assert top("support team email") == 3


def test_identical_text_has_distance_zero(client, three_topics):
    hit = client.get("/search", params={"q": SHIPPING, "k": 1}).json()["hits"][0]
    assert hit["distance"] == pytest.approx(0, abs=1e-4)


def test_k_limits_results_and_larger_k_returns_everything_available(client, three_topics):
    assert len(client.get("/search", params={"q": "refund", "k": 2}).json()["hits"]) == 2
    assert len(client.get("/search", params={"q": "refund", "k": 20}).json()["hits"]) == 3


def test_empty_database_returns_no_hits(client):
    assert client.get("/search", params={"q": "anything"}).json()["hits"] == []


def test_document_filter_returns_only_that_document(client, three_topics):
    other = upload(client, make_pdf(["Warranty lasts two years from purchase."]), "warranty.pdf")
    other_id = other.json()["id"]

    hits = client.get("/search", params={"q": "refund", "document_id": other_id, "k": 10}).json()[
        "hits"
    ]
    assert len(hits) == 1
    assert hits[0]["document_id"] == other_id

    both = client.get("/search", params={"q": "refund", "k": 10}).json()["hits"]
    assert {h["document_id"] for h in both} == {three_topics["id"], other_id}


def test_unknown_document_is_not_found(client, three_topics):
    assert client.get("/search", params={"q": "refund", "document_id": 999}).status_code == 404


@pytest.mark.parametrize(
    "params",
    [{"q": ""}, {"q": "x" * 1001}, {"q": "ok", "k": 0}, {"q": "ok", "k": 21}, {}],
)
def test_bad_parameters_are_rejected(client, params):
    assert client.get("/search", params=params).status_code == 422


def test_filtered_search_still_finds_a_small_document_next_to_a_huge_one(client, db):
    """Regression for the HNSW post-filter trap.

    Without `hnsw.iterative_scan`, the index returns its ~40 globally nearest chunks
    (all from the big document) and the document filter then discards every one,
    returning zero hits even though the small document has matching chunks.

    The size matters: with ~10-100 chunks in the small document the planner prefers a
    plain btree index and results are correct by accident. From ~300 (about 9% of the
    table) it prefers HNSW and the trap triggers. So the bug comes and goes as data grows.
    """
    embedder = FakeEmbedder()
    db.execute(
        "INSERT INTO documents (filename, sha256, page_count, user_id) "
        "SELECT v.name, v.sha, 1, u.id FROM users u, (VALUES ('big', 'a'), ('small', 'b'))"
        " AS v(name, sha)"
    )
    big_id, small_id = (r[0] for r in db.execute("SELECT id FROM documents ORDER BY id"))

    def rows(doc_id, texts):
        vecs = embedder.embed_passages(texts)
        return [
            (doc_id, 1, i, t, "[" + ",".join(map(str, v)) + "]")
            for i, (t, v) in enumerate(zip(texts, vecs, strict=True))
        ]

    big = rows(big_id, [f"alpha beta gamma delta {i}" for i in range(3000)])
    small = rows(small_id, [f"zebra quartz mango {i}" for i in range(300)])
    with db.cursor() as cur:
        cur.executemany(
            "INSERT INTO chunks (document_id, page_number, chunk_index, content, embedding) "
            "VALUES (%s, %s, %s, %s, %s::vector)",
            big + small,
        )
    db.execute("ANALYZE chunks")

    hits = client.get(
        "/search", params={"q": "alpha beta gamma delta", "document_id": small_id, "k": 5}
    ).json()["hits"]
    assert len(hits) == 5
    assert {h["document_id"] for h in hits} == {small_id}


def test_hits_carry_kind_and_no_bbox_for_the_pypdf_baseline(client, three_topics):
    # The default test parser is pypdf: whole-page text, no layout, so no box.
    hit = client.get("/search", params={"q": "refund"}).json()["hits"][0]
    assert hit["kind"] == "text"
    assert hit["bbox"] is None


def test_hits_return_the_stored_bbox_and_kind(client, db):
    """A table chunk keeps its region, so the viewer can outline exactly that table."""
    embedder = FakeEmbedder()
    db.execute(
        "INSERT INTO documents (filename, sha256, page_count, user_id) "
        "SELECT 't.pdf', 'x', 3, id FROM users"
    )
    content = "| Plan | Price |\n|---|---|\n| Pro | 20 |"
    vec = "[" + ",".join(map(str, embedder.embed_passages([content])[0])) + "]"
    db.execute(
        "INSERT INTO chunks (document_id, page_number, chunk_index, content, kind, bbox,"
        " embedding) VALUES (1, 3, 0, %s, 'table', %s::jsonb, %s::vector)",
        (content, '{"l": 0.1, "t": 0.25, "r": 0.9, "b": 0.5}', vec),
    )
    hit = client.get("/search", params={"q": content}).json()["hits"][0]
    assert hit["kind"] == "table"
    assert hit["page_number"] == 3
    assert hit["bbox"] == {"l": 0.1, "t": 0.25, "r": 0.9, "b": 0.5}
