"""Keyword and hybrid retrieval (ADR 0027). Uses the fake embedder, so these tests check the
SQL and the fusion wiring, not model quality."""

import pytest
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf

PAGES = [
    "Refund policy. Customers may return any item within 30 days for a full refund.",
    "Part number XQ-7731 is the replacement valve for the model B pump.",
    "Shipping takes five business days. Express shipping takes two business days.",
]


@pytest.fixture
def docs(client):
    assert upload(client, make_pdf(PAGES), "catalog.pdf").status_code == 202
    return client


def pages(client, **params):
    r = client.get("/search", params=params)
    assert r.status_code == 200, r.text
    return [h["page_number"] for h in r.json()["hits"]]


def test_keyword_finds_an_exact_identifier(docs):
    assert pages(docs, q="XQ-7731", mode="keyword", k=1) == [2]


def test_keyword_matches_any_meaningful_word_and_stems(docs):
    # "returning" stems to "return"; stop words ("how", "to", "the") are dropped.
    assert pages(docs, q="how to start returning the item", mode="keyword", k=1) == [1]


def test_keyword_returns_nothing_when_no_word_matches(docs):
    assert pages(docs, q="xyzzy plugh", mode="keyword") == []
    assert pages(docs, q="the and of", mode="keyword") == []  # only stop words


def test_keyword_hits_still_carry_a_real_distance(docs):
    hit = docs.get("/search", params={"q": "XQ-7731", "mode": "keyword"}).json()["hits"][0]
    assert 0 <= hit["distance"] <= 2


def test_hybrid_contains_the_keyword_match_and_respects_k(docs):
    got = pages(docs, q="XQ-7731", mode="hybrid", k=2)
    assert len(got) == 2
    assert 2 in got
    assert len(pages(docs, q="refund", mode="hybrid", k=20)) == 3  # no duplicates


def test_hybrid_with_no_keyword_match_falls_back_to_dense_results(docs):
    assert len(pages(docs, q="xyzzy plugh", mode="hybrid", k=3)) == 3


def test_document_filter_applies_to_keyword_search(client):
    a = upload(client, make_pdf(["Valve XQ-7731 in stock."]), "a.pdf").json()
    upload(client, make_pdf(["Valve XQ-7731 on backorder."]), "b.pdf")
    other = a.get("document_id") or a.get("id")
    r = client.get("/search", params={"q": "XQ-7731", "mode": "keyword", "document_id": other})
    names = {h["filename"] for h in r.json()["hits"]}
    assert names == {"a.pdf"}


def test_default_mode_is_dense_and_bad_mode_is_rejected(docs):
    assert docs.get("/search", params={"q": "refund", "mode": "magic"}).status_code == 422
    assert len(pages(docs, q="refund")) == 3


def test_ask_accepts_mode(make_client):
    from fakes import FakeLLM

    client = make_client(llm=FakeLLM())  # never the real LLM
    upload(client, make_pdf(PAGES), "catalog.pdf")
    r = client.post("/ask", json={"question": "XQ-7731", "mode": "keyword"})
    assert r.status_code == 200
    assert '"page_number": 2' in r.text
