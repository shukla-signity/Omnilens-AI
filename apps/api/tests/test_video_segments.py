"""Per-sentence timestamps: a video chunk must keep the time of EVERY sentence, not just its
start, so the model can cite the exact line (regression for "every citation says 00:00")."""

import pytest
from fakes import FakeLLM, FakeTranscriber
from helpers import ingest_pending_video, upload_video
from test_ask import parse_sse

from omnilens_api.ingest.transcribe import Segment
from omnilens_api.ingest.video import window_segments
from omnilens_api.prompting import build_user_prompt
from omnilens_api.retrieval import Hit

# The shape of the real meeting.mp4: three topics, spoken at 0 s, 14 s and 26 s.
MEETING = [
    Segment(0.0, 2.0, "Welcome everyone to the planning meeting."),
    Segment(4.2, 8.0, "Customers can return any item within thirty days."),
    Segment(14.1, 15.6, "Next topic is shipping."),
    Segment(18.2, 20.4, "Express shipping takes two business days."),
    Segment(26.6, 28.2, "Finally the office move."),
    Segment(28.2, 37.3, "We are relocating to the new building in March."),
]


def test_a_chunk_keeps_the_sentences_it_was_built_from():
    (chunk,) = window_segments(MEETING, target_s=60)
    assert chunk.segments == MEETING
    assert [s.start_s for s in chunk.segments] == [0.0, 4.2, 14.1, 18.2, 26.6, 28.2]


def test_overlapping_windows_each_keep_their_own_sentences():
    chunks = window_segments(MEETING, target_s=20)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.segments[0].start_s == chunk.start_s
        assert chunk.segments[-1].end_s == chunk.end_s
        assert chunk.content == " ".join(s.text for s in chunk.segments)


def transcript_hit(segments):
    return Hit(
        1, 1, "meeting.mp4", None, 0, "joined text", 0.1, "transcript", None, 0.0, 37.3, segments
    )


def test_the_prompt_shows_a_time_on_every_sentence():
    segments = [{"s": s.start_s, "e": s.end_s, "t": s.text} for s in MEETING]
    prompt = build_user_prompt("summary?", [transcript_hit(segments)])
    assert "[00:00] Welcome everyone to the planning meeting." in prompt
    assert "[00:14] Next topic is shipping." in prompt
    assert "[00:18] Express shipping takes two business days." in prompt
    assert "[00:26] Finally the office move." in prompt
    # exactly one timestamped line per sentence, in order
    lines = [ln for ln in prompt.splitlines() if ln.startswith("[")]
    assert [ln[:7] for ln in lines] == [
        "[00:00]",
        "[00:04]",
        "[00:14]",
        "[00:18]",
        "[00:26]",
        "[00:28]",
    ]


def test_old_video_rows_without_segments_fall_back_to_the_plain_text():
    prompt = build_user_prompt("q?", [transcript_hit(None)])
    assert "joined text" in prompt and "[00:" not in prompt


def test_pdf_sources_are_unchanged():
    pdf = Hit(2, 1, "a.pdf", 4, 0, "Warranty lasts two years.", 0.2)
    prompt = build_user_prompt("q?", [pdf])
    assert 'page="4"' in prompt and "Warranty lasts two years." in prompt


@pytest.fixture
def video_client(make_client):
    client = make_client(llm=FakeLLM(["Shipping is covered [00:14]."]))
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(MEETING))
    return client


def test_segments_are_stored_with_the_chunks(video_client, db):
    # Small children together must hold every sentence with its own time, and so must the one
    # parent (what the LLM reads), which keeps them in order.
    rows = db.execute("SELECT segments FROM chunks ORDER BY chunk_index").fetchall()
    assert len(rows) > 2
    (parent_segments,) = db.execute("SELECT segments FROM parents").fetchone()
    assert [s["s"] for s in parent_segments] == [0.0, 4.2, 14.1, 18.2, 26.6, 28.2]
    stored = {seg["s"]: seg["t"] for (segs,) in rows for seg in segs}
    assert sorted(stored) == [0.0, 4.2, 14.1, 18.2, 26.6, 28.2]
    assert stored[14.1] == "Next topic is shipping."
    assert all(set(seg) == {"s", "e", "t"} for (segs,) in rows for seg in segs)


def test_embedding_text_stays_plain_without_timestamps(video_client, db):
    contents = [c for (c,) in db.execute("SELECT content FROM chunks")]
    assert all("[00:" not in c for c in contents)
    assert any(c.startswith("Welcome everyone") for c in contents)


def test_search_and_ask_sources_expose_the_segments(video_client):
    top = video_client.get("/search", params={"q": "next topic is shipping"}).json()["hits"][0]
    by_start = {seg["s"]: seg["t"] for seg in top["segments"]}
    assert by_start[14.1] == "Next topic is shipping."
    events = parse_sse(video_client.post("/ask", json={"question": "shipping"}).text)
    source = events[0][1]["sources"][0]
    assert {"s", "e", "t"} <= set(source["segments"][0])


def test_the_model_is_given_the_per_sentence_times(video_client):
    video_client.post("/ask", json={"question": "give me a summary with timestamps"})
    _, user = video_client.app.state.llm.calls[0]
    assert "[00:14] Next topic is shipping." in user
    assert "[00:26] Finally the office move." in user


def test_segments_column_is_nullable_jsonb(db):
    kind, nullable = db.execute(
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'chunks' AND column_name = 'segments'"
    ).fetchone()
    assert (kind, nullable) == ("jsonb", "YES")


# ---- reprocess: old videos have no segments, and a duplicate upload does nothing ----------


def test_reprocess_requeues_a_ready_video_and_replaces_its_chunks(video_client, db):
    doc_id = db.execute("SELECT id FROM documents").fetchone()[0]
    before = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    db.execute("UPDATE chunks SET segments = NULL")  # what a pre-fix video looks like
    resp = video_client.post(f"/documents/{doc_id}/reprocess")
    assert resp.status_code == 202 and resp.json()["status"] == "queued"
    assert db.execute("SELECT kind FROM jobs WHERE status = 'queued'").fetchone()[0] == (
        "ingest_video"
    )
    ingest_pending_video(video_client, FakeTranscriber(MEETING))
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == before  # replaced, not added
    assert db.execute("SELECT bool_and(segments IS NOT NULL) FROM chunks").fetchone()[0] is True


def test_reprocess_picks_the_pdf_job_for_a_pdf(client, db):
    from helpers import upload_and_ingest
    from pdf_factory import make_pdf

    doc_id = upload_and_ingest(client, make_pdf(["Hello there."])).json()["id"]
    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 202
    assert db.execute("SELECT kind FROM jobs WHERE status = 'queued'").fetchone()[0] == "ingest_pdf"


def test_reprocess_refuses_a_document_that_is_still_being_processed(client):
    doc_id = upload_video(client).json()["id"]  # status: queued
    assert client.post(f"/documents/{doc_id}/reprocess").status_code == 409


def test_reprocess_unknown_document_is_404(client):
    assert client.post("/documents/999/reprocess").status_code == 404


# ---- full transcript for the player's side panel ------------------------------------------


def test_transcript_lists_every_sentence_once_in_order_despite_overlapping_chunks(video_client):
    doc_id = video_client.get("/documents").json()[0]["id"]
    rows = video_client.get(f"/documents/{doc_id}/transcript").json()
    assert [r["start_s"] for r in rows] == [0.0, 4.2, 14.1, 18.2, 26.6, 28.2]  # no duplicates
    assert rows[2] == {"start_s": 14.1, "end_s": 15.6, "text": "Next topic is shipping."}


def test_transcript_of_an_old_video_falls_back_to_its_chunks(video_client, db):
    doc_id = video_client.get("/documents").json()[0]["id"]
    db.execute("UPDATE chunks SET segments = NULL")
    rows = video_client.get(f"/documents/{doc_id}/transcript").json()
    assert len(rows) >= 2 and rows[0]["start_s"] == 0.0 and "Welcome" in rows[0]["text"]


def test_transcript_of_a_pdf_or_unknown_document_is_404(client):
    from helpers import upload_and_ingest
    from pdf_factory import make_pdf

    pdf_id = upload_and_ingest(client, make_pdf(["Hello."])).json()["id"]
    assert client.get(f"/documents/{pdf_id}/transcript").status_code == 404
    assert client.get("/documents/999/transcript").status_code == 404
