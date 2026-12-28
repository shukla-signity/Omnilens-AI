"""Rerank mode: hybrid candidates re-ordered by a cross-encoder (ADR 0028).

The fake reranker scores by shared question words, so these tests prove the plumbing and
that the reranker, not the retrieval order, decides the final ranking."""

import asyncio

from fakes import FakeLLM, FakeReranker
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf

from omnilens_api.retrieval import Hit, rerank_hits

PAGES = [
    "Refund policy. Customers may return any item within 30 days for a full refund.",
    "Part number XQ-7731 is the replacement valve for the model B pump.",
    "Shipping takes five business days. Express shipping takes two business days.",
]


def hit(chunk_id: int, content: str) -> Hit:
    return Hit(chunk_id, 1, "a.pdf", 1, chunk_id, content, 0.5)


def test_rerank_hits_orders_by_score_and_keeps_k():
    out = asyncio.run(
        rerank_hits(
            FakeReranker(), "refund days", [hit(1, "x"), hit(2, "refund days"), hit(3, "refund")], 2
        )
    )
    assert [h.chunk_id for h in out] == [2, 3]
    assert [h.rerank_score for h in out] == [2.0, 1.0]


def test_rerank_hits_on_nothing_does_not_call_the_model():
    fake = FakeReranker()
    assert asyncio.run(rerank_hits(fake, "q", [], 5)) == []
    assert fake.calls == []


def test_rerank_hits_ties_keep_the_incoming_order():
    out = asyncio.run(
        rerank_hits(FakeReranker(), "zzz", [hit(7, "a"), hit(8, "b"), hit(9, "c")], 3)
    )
    assert [h.chunk_id for h in out] == [7, 8, 9]


def test_search_rerank_mode_returns_scores_and_respects_k(client):
    upload(client, make_pdf(PAGES), "catalog.pdf")
    body = client.get(
        "/search", params={"q": "express shipping days", "mode": "rerank", "k": 2}
    ).json()
    assert len(body["hits"]) == 2
    assert body["hits"][0]["page_number"] == 3
    assert body["hits"][0]["rerank_score"] >= body["hits"][1]["rerank_score"]


def test_other_modes_have_no_rerank_score(client):
    upload(client, make_pdf(PAGES), "catalog.pdf")
    for mode in ("dense", "keyword", "hybrid"):
        hits = client.get("/search", params={"q": "refund", "mode": mode}).json()["hits"]
        assert hits and all(h["rerank_score"] is None for h in hits)


def test_rerank_sees_all_candidates_not_just_k(make_client):
    fake = FakeReranker()
    client = make_client(reranker=fake)
    upload(client, make_pdf(PAGES), "catalog.pdf")
    client.get("/search", params={"q": "refund", "mode": "rerank", "k": 1})
    assert fake.calls == [("refund", 3)]  # all 3 chunks scored, only 1 returned


def test_rerank_on_empty_database_returns_no_hits(client):
    r = client.get("/search", params={"q": "anything", "mode": "rerank"})
    assert r.status_code == 200 and r.json()["hits"] == []


def test_ask_rerank_mode_includes_scores_in_sources(make_client):
    client = make_client(llm=FakeLLM())  # never the real LLM
    upload(client, make_pdf(PAGES), "catalog.pdf")
    r = client.post("/ask", json={"question": "XQ-7731 valve", "mode": "rerank", "k": 1})
    assert r.status_code == 200
    assert '"rerank_score": 3.0' in r.text


def test_the_reranker_loads_once_even_when_two_first_questions_race():
    import threading
    import time

    from fakes import FakeReranker

    from omnilens_api.rerank import LazyReranker

    loads = []

    def load():
        loads.append(1)
        time.sleep(0.1)  # long enough for the other thread to arrive
        return FakeReranker()

    lazy = LazyReranker(load)
    assert loads == []  # creating it costs nothing
    threads = [threading.Thread(target=lazy.score, args=("a", ["a b"])) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert loads == [1]
    assert lazy.score("a", ["a b", "c"]) == [1.0, 0.0]
