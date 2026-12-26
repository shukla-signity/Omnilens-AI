"""Parent-child (small-to-big) chunking: the builders, the schema, and the swap at query time."""

from fakes import FakeTranscriber
from helpers import ingest_pending_video, upload_and_ingest, upload_video
from pdf_factory import make_pdf

from omnilens_api.ingest.chunking import chunk_hierarchical
from omnilens_api.ingest.layout import Block
from omnilens_api.ingest.transcribe import Segment
from omnilens_api.ingest.video import build_parents, group_segments


def segs(n: int, length: float = 5.0) -> list[Segment]:
    return [Segment(i * length, (i + 1) * length, f"word{i}") for i in range(n)]


# --- video builders (pure) -----------------------------------------------------------------


def test_groups_do_not_overlap_and_cover_every_sentence_once():
    groups = group_segments(segs(40), target_s=60)  # 200 s of speech
    assert len(groups) > 1
    assert [s for g in groups for s in g] == segs(40)  # same sentences, same order, no repeats
    assert all(g[-1].end_s - g[0].start_s <= 60 for g in groups)


def test_a_group_always_takes_its_first_sentence_even_if_too_long():
    long = [Segment(0, 100, "x" * 50), Segment(100, 105, "short")]
    assert [len(g) for g in group_segments(long, target_s=10)] == [1, 1]


def test_children_live_inside_their_parent_and_never_straddle_two():
    parents = build_parents(group_segments(segs(40), target_s=60), child_target_s=12)
    assert len(parents) > 1
    for p in parents:
        assert p.children
        assert all(p.start_s <= c.start_s and c.end_s <= p.end_s for c in p.children)
        assert all(c.end_s - c.start_s <= 12 for c in p.children)
        assert p.children[0].start_s == p.start_s and p.children[-1].end_s == p.end_s


def test_child_indexes_count_up_across_the_whole_video():
    parents = build_parents(group_segments(segs(40), target_s=60))
    indexes = [c.chunk_index for p in parents for c in p.children]
    assert indexes == list(range(len(indexes)))


def test_a_parent_keeps_every_sentence_with_its_own_time():
    (parent,) = build_parents(group_segments(segs(4)))
    assert [(s.start_s, s.text) for s in parent.segments] == [
        (0.0, "word0"),
        (5.0, "word1"),
        (10.0, "word2"),
        (15.0, "word3"),
    ]
    assert parent.content == "word0 word1 word2 word3"


# --- PDF builder (pure) --------------------------------------------------------------------


def text(page: int, body: str) -> Block:
    return Block(page, "text", body, (0.1, 0.1, 0.9, 0.2))


def test_a_parent_holds_the_neighbouring_paragraphs_and_children_are_smaller():
    blocks = [text(1, f"Paragraph {i}. " + "word " * 30) for i in range(6)]  # ~160 chars each
    h = chunk_hierarchical(blocks, child_max_chars=400, parent_max_chars=1000)
    assert len(h.parents) >= 1
    assert all(len(p.content) <= 1000 for p in h.parents)
    assert max(len(c.content) for c in h.chunks) <= 400
    assert all(c.parent_ix is not None for c in h.chunks)
    # a parent is longer than the child that points at it
    child = h.chunks[0]
    assert len(h.parents[child.parent_ix].content) > len(child.content)


def test_a_parent_never_crosses_a_page():
    blocks = [text(1, "alpha " * 20), text(2, "beta " * 20)]
    h = chunk_hierarchical(blocks, parent_max_chars=5000)
    assert [p.page_number for p in h.parents] == [1, 2]
    assert all(h.parents[c.parent_ix].page_number == c.page_number for c in h.chunks)


def test_tables_have_no_parent_and_chunk_index_follows_reading_order():
    blocks = [
        text(1, "intro " * 10),
        Block(1, "table", "| a | b |\n|---|---|\n| 1 | 2 |", (0, 0.3, 1, 0.5)),
        text(1, "outro " * 10),
    ]
    h = chunk_hierarchical(blocks)
    assert [c.kind for c in h.chunks] == ["text", "table", "text"]
    assert [c.chunk_index for c in h.chunks] == [0, 1, 2]
    assert [c.parent_ix for c in h.chunks] == [0, None, 1]


def test_parent_text_has_no_repeated_overlap_from_its_children():
    # One long paragraph: children overlap each other, the parent must contain the text once.
    body = " ".join(f"w{i}" for i in range(300))  # ~1,200 chars
    h = chunk_hierarchical([text(1, body)], child_max_chars=300, parent_max_chars=5000)
    assert len(h.chunks) > 2
    assert h.parents[0].content == body


# --- end to end: ingest, then search swaps child for parent ---------------------------------


def long_talk() -> list[Segment]:
    # 24 sentences of 10 s: refunds first, shipping later. Parents are ~60 s (6 sentences).
    out = []
    for i in range(24):
        topic = "refund policy returns" if i < 12 else "shipping delivery freight"
        out.append(Segment(i * 10.0, (i + 1) * 10.0, f"Sentence {i} about {topic} item{i}."))
    return out


def test_video_ingest_stores_parents_and_links_every_child(client, db):
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(long_talk()))
    parents = db.execute("SELECT count(*) FROM parents").fetchone()[0]
    children = db.execute("SELECT count(*) FROM chunks WHERE parent_id IS NOT NULL").fetchone()[0]
    assert parents >= 2 and children > parents
    assert db.execute("SELECT count(*) FROM chunks WHERE parent_id IS NULL").fetchone()[0] == 0
    # a child lies inside its parent's time range
    bad = db.execute(
        "SELECT count(*) FROM chunks c JOIN parents p ON p.id = c.parent_id"
        " WHERE c.start_s < p.start_s OR c.end_s > p.end_s"
    ).fetchone()[0]
    assert bad == 0


def test_search_returns_the_parent_text_but_keeps_the_matched_child_spot(client):
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(long_talk()))
    q = "Sentence 15 about shipping delivery freight item15"
    child = client.get("/search", params={"q": q, "k": 1, "expand": "false"}).json()["hits"][0]
    parent = client.get("/search", params={"q": q, "k": 1}).json()["hits"][0]
    assert child["parent_id"] == parent["parent_id"] is not None
    assert len(parent["content"]) > len(child["content"])  # the LLM reads more than matched
    assert parent["start_s"] <= child["start_s"] and child["end_s"] <= parent["end_s"]
    assert (parent["matched_start_s"], parent["matched_end_s"]) == (
        child["start_s"],
        child["end_s"],
    )
    assert len(parent["segments"]) > len(child["segments"])  # every sentence keeps its time


def test_two_children_of_one_parent_come_back_as_one_source(client):
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(long_talk()))
    q = "shipping delivery freight"
    flat = client.get("/search", params={"q": q, "k": 6, "expand": "false"}).json()["hits"]
    grouped = client.get("/search", params={"q": q, "k": 6}).json()["hits"]
    assert len({h["parent_id"] for h in flat}) < len(flat)  # several children share a parent
    assert len(grouped) == len({h["parent_id"] for h in flat})
    assert len({h["parent_id"] for h in grouped}) == len(grouped)  # no parent twice


def test_a_chunk_without_a_parent_is_returned_as_it_is(client, db):
    upload_and_ingest(client, make_pdf(["Warranty lasts two years."]))
    db.execute("UPDATE chunks SET parent_id = NULL")  # like a document from before parents
    hit = client.get("/search", params={"q": "warranty"}).json()["hits"][0]
    assert hit["parent_id"] is None and "Warranty" in hit["content"]


def test_pdf_ingest_gives_text_chunks_a_parent_on_the_same_page(client, db):
    pages = ["First page text about warranty. " * 20, "Second page text about returns. " * 20]
    upload_and_ingest(client, make_pdf(pages))
    rows = db.execute(
        "SELECT c.page_number, p.page_number FROM chunks c JOIN parents p ON p.id = c.parent_id"
    ).fetchall()
    assert rows and all(child == parent for child, parent in rows)
    hit = client.get("/search", params={"q": "warranty"}).json()["hits"][0]
    assert hit["parent_id"] is not None and hit["page_number"] == 1


def test_reprocessing_replaces_parents_instead_of_piling_them_up(client, db):
    doc_id = upload_video(client).json()["id"]
    ingest_pending_video(client, FakeTranscriber(long_talk()))
    first = db.execute("SELECT count(*) FROM parents").fetchone()[0]
    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 202
    ingest_pending_video(client, FakeTranscriber(long_talk()))
    assert db.execute("SELECT count(*) FROM parents").fetchone()[0] == first


def test_deleting_the_document_removes_its_parents(client, db):
    upload_and_ingest(client, make_pdf(["Some page text. " * 30]))
    assert db.execute("SELECT count(*) FROM parents").fetchone()[0] > 0
    db.execute("DELETE FROM documents")
    assert db.execute("SELECT count(*) FROM parents").fetchone()[0] == 0
