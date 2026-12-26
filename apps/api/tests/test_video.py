"""Video upload, ingest and search with a FAKE speech-to-text model (no Whisper, no ffmpeg)."""

import pytest
from fakes import FakeTranscriber
from helpers import ingest_pending, ingest_pending_video, make_mp4, upload_video
from pdf_factory import make_pdf

from omnilens_api.ingest.transcribe import MediaError, Segment


def test_mp4_upload_is_accepted_as_a_video_and_queues_an_ingest_video_job(client, db, uploads):
    resp = upload_video(client)
    assert resp.status_code == 202
    body = resp.json()
    assert (body["media_type"], body["status"], body["filename"]) == (
        "video",
        "queued",
        "meeting.mp4",
    )
    assert body["page_count"] is None and body["duration_s"] is None
    assert db.execute("SELECT kind FROM jobs").fetchone()[0] == "ingest_video"
    assert [p.name for p in uploads.iterdir()] == [f"{body['sha256']}.mp4"]


def test_a_pdf_still_goes_to_the_pdf_job(client, db):
    upload = client.post(
        "/documents", files={"file": ("a.pdf", make_pdf(["hello"]), "application/pdf")}
    )
    assert upload.json()["media_type"] == "pdf"
    assert db.execute("SELECT kind FROM jobs").fetchone()[0] == "ingest_pdf"


def test_type_comes_from_the_bytes_not_the_name_or_content_type(client, db):
    # An MP4 named .pdf with a PDF content type is still a video; text named .mp4 is nothing.
    r = client.post("/documents", files={"file": ("x.pdf", make_mp4(), "application/pdf")})
    assert r.json()["media_type"] == "video"
    r = client.post("/documents", files={"file": ("x.mp4", b"not media at all", "video/mp4")})
    assert r.status_code == 415


def test_video_has_its_own_size_limit_and_leaves_no_file_behind(make_client, db, uploads):
    client = make_client(max_video_upload_bytes=1000)
    assert upload_video(client, make_mp4(b"x" * 5000)).status_code == 413
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert list(uploads.iterdir()) == []  # the temp file was cleaned up


def test_pdf_limit_does_not_apply_to_video_and_the_other_way_round(make_client):
    client = make_client(max_upload_bytes=100, max_video_upload_bytes=100_000)
    assert upload_video(client, make_mp4(b"x" * 5000)).status_code == 202  # over the PDF limit
    big_pdf = client.post(
        "/documents", files={"file": ("a.pdf", make_pdf(["x " * 500]), "application/pdf")}
    )
    assert big_pdf.status_code == 413


def test_same_video_twice_is_one_document_and_one_job(client, db):
    first = upload_video(client)
    again = upload_video(client)
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["already_uploaded"] is True and again.json()["id"] == first.json()["id"]
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_worker_transcribes_windows_and_stores_timestamped_chunks(client, db):
    doc_id = upload_video(client).json()["id"]
    transcriber = FakeTranscriber()
    ingest_pending_video(client, transcriber)

    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["duration_s"]) == ("ready", 22.0)
    assert doc["page_count"] is None
    # Small children (about one sentence each here) are what search finds ...
    assert doc["chunk_count"] == 3
    kind, page, start, end = db.execute(
        "SELECT kind, page_number, start_s, end_s FROM chunks ORDER BY chunk_index"
    ).fetchone()
    assert (kind, page, start, end) == ("transcript", None, 0.0, 6.0)
    # ... and one parent holds the whole 22 s that the LLM will read.
    p_start, p_end, content = db.execute("SELECT start_s, end_s, content FROM parents").fetchone()
    assert (p_start, p_end) == (0.0, 22.0)
    assert "refund policy" in content and "shipping" in content
    assert transcriber.paths[0].name.endswith(".mp4")


def test_a_long_transcript_becomes_consecutive_parents_with_small_children_inside(client, db):
    segments = [
        Segment(i * 10.0, (i + 1) * 10.0, f"sentence number {i} about topic {i}") for i in range(30)
    ]
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(segments))
    parents = db.execute("SELECT start_s, end_s FROM parents ORDER BY start_s").fetchall()
    assert len(parents) > 1
    assert parents[0][0] == 0.0 and parents[-1][1] == 300.0
    assert all(20 <= end - start <= 90 for start, end in parents)  # topic-sized, not runts
    # Parents tile the video: each one starts where the previous ended, no gap, no overlap.
    assert all(b[0] == a[1] for a, b in zip(parents, parents[1:], strict=False))
    children = db.execute("SELECT start_s, end_s FROM chunks ORDER BY chunk_index").fetchall()
    assert len(children) > len(parents)
    assert all(end - start <= 12 or end - start == 10 for start, end in children)


def test_reprocessing_a_video_replaces_its_chunks_instead_of_duplicating(client, db):
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber())
    before = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    db.execute("UPDATE documents SET status = 'queued'")
    db.execute("INSERT INTO jobs (kind, payload) VALUES ('ingest_video', '{\"document_id\": 1}')")
    ingest_pending_video(client, FakeTranscriber())
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == before
    assert db.execute("SELECT count(*) FROM parents").fetchone()[0] == 1


def test_video_without_speech_fails_with_a_clear_message_and_is_not_retried(client, db):
    doc_id = upload_video(client).json()["id"]
    ingest_pending_video(client, FakeTranscriber(segments=[], duration_s=30.0))
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed" and "No speech" in doc["error"]
    assert db.execute("SELECT attempts FROM jobs").fetchone()[0] == 1  # permanent: no retry


def test_unreadable_media_fails_permanently_with_the_reason(client, db):
    doc_id = upload_video(client).json()["id"]
    ingest_pending_video(
        client, FakeTranscriber(error=MediaError("Could not read this video: bad"))
    )
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed" and "Could not read this video" in doc["error"]
    assert db.execute("SELECT attempts FROM jobs").fetchone()[0] == 1


def test_a_worker_without_whisper_fails_the_video_clearly(client):
    doc_id = upload_video(client).json()["id"]
    ingest_pending(client)  # the default test worker has no transcriber
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed" and "speech-to-text" in doc["error"]


def test_missing_original_fails_permanently(client, uploads):
    doc_id = upload_video(client).json()["id"]
    for f in uploads.iterdir():
        f.unlink()
    ingest_pending_video(client, FakeTranscriber())
    assert "missing" in client.get(f"/documents/{doc_id}").json()["error"]


@pytest.fixture
def transcribed(client):
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber())
    return client


def test_search_finds_a_transcript_chunk_and_reports_its_time_not_a_page(transcribed):
    hit = transcribed.get("/search", params={"q": "refund policy thirty days"}).json()["hits"][0]
    assert hit["kind"] == "transcript"
    assert hit["page_number"] is None and hit["bbox"] is None
    assert (hit["start_s"], hit["end_s"]) == (0.0, 22.0)
    assert hit["filename"] == "meeting.mp4"


def test_pdfs_and_videos_are_searched_together(transcribed):
    transcribed.post(
        "/documents",
        files={"file": ("p.pdf", make_pdf(["Warranty lasts two years."]), "application/pdf")},
    )
    ingest_pending(transcribed)
    hits = transcribed.get("/search", params={"q": "refund policy"}).json()["hits"]
    assert {h["kind"] for h in hits} == {"transcript", "text"}


def test_video_file_is_served_as_mp4_with_range_support(client):
    data = make_mp4(b"y" * 5000)
    doc_id = upload_video(client, data).json()["id"]
    full = client.get(f"/documents/{doc_id}/file")
    assert full.status_code == 200 and full.content == data
    assert full.headers["content-type"] == "video/mp4"
    part = client.get(f"/documents/{doc_id}/file", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == data[100:200]


def test_listing_shows_media_type_and_duration(transcribed):
    (doc,) = transcribed.get("/documents").json()
    assert (doc["media_type"], doc["duration_s"], doc["chunk_count"]) == ("video", 22.0, 3)
