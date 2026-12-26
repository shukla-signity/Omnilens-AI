"""P3.5 step 6: audio files, real MIME types, and uploading straight into a chat."""

import pytest
from fakes import FakeLLM, FakeTranscriber
from helpers import ingest_pending_video, make_mp4
from test_ask import parse_sse

from omnilens_api.routes.documents import _sniff

# Just enough bytes for each signature; the fake transcriber never decodes them.
MP3_ID3 = b"ID3\x04\x00\x00" + b"\x00" * 64
MP3_FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 64  # no ID3 tag: starts with an MPEG frame
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64
M4A = b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (MP3_ID3, ("audio", "audio/mpeg")),
        (MP3_FRAME, ("audio", "audio/mpeg")),
        (WAV, ("audio", "audio/wav")),
        (M4A, ("audio", "audio/mp4")),
        (make_mp4(), ("video", "video/mp4")),
        (WEBM, ("video", "video/webm")),
        (b"%PDF-1.7\n", ("pdf", "application/pdf")),
    ],
    ids=["mp3-id3", "mp3-frame", "wav", "m4a", "mp4", "webm", "pdf"],
)
def test_sniff_recognises_each_format_from_its_bytes(head, expected):
    assert _sniff(head) == expected


@pytest.mark.parametrize(
    "head",
    [b"RIFF\x24\x00\x00\x00AVI LIST", b"PK\x03\x04 an xlsx is a zip", b"hello"],
    ids=["riff-but-avi", "xlsx", "text"],
)
def test_other_files_are_still_rejected(client, head):
    resp = client.post("/documents", files={"file": ("x.mp3", head, "audio/mpeg")})
    assert resp.status_code == 415


def upload(client, data, name, **form):
    return client.post(
        "/documents", files={"file": (name, data, "application/octet-stream")}, data=form
    )


def test_audio_upload_is_stored_queued_and_served_with_its_real_type(client, db, uploads):
    body = upload(client, MP3_ID3, "call.mp3").json()
    assert (body["media_type"], body["mime_type"], body["status"]) == (
        "audio",
        "audio/mpeg",
        "queued",
    )
    assert db.execute("SELECT kind FROM jobs").fetchone()[0] == "ingest_video"
    assert [p.name for p in uploads.iterdir()] == [f"{body['sha256']}.audio"]
    file = client.get(f"/documents/{body['id']}/file")
    assert file.headers["content-type"] == "audio/mpeg"


def test_audio_is_transcribed_searchable_and_has_a_transcript(make_client):
    client = make_client(llm=FakeLLM(["Thirty days [00:06]."]))
    doc = upload(client, WAV, "memo.wav").json()
    ingest_pending_video(client, FakeTranscriber())
    ready = client.get(f"/documents/{doc['id']}").json()
    assert (ready["status"], ready["media_type"]) == ("ready", "audio")
    assert ready["duration_s"]
    assert client.get(f"/documents/{doc['id']}/transcript").status_code == 200

    hits = client.get("/search", params={"q": "refund policy thirty days"}).json()["hits"]
    assert hits and hits[0]["document_id"] == doc["id"] and hits[0]["start_s"] is not None


def test_files_from_before_this_step_keep_their_old_content_type(client, db):
    body = upload(client, make_mp4(), "old.mp4").json()
    db.execute("UPDATE documents SET mime_type = NULL")  # as stored before migration 0008
    assert client.get(f"/documents/{body['id']}/file").headers["content-type"] == "video/mp4"


def test_upload_into_a_chat_attaches_the_document_at_once(make_client):
    client = make_client(llm=FakeLLM(["x"]))
    cid = client.post("/conversations", json={}).json()["id"]
    doc = upload(client, WAV, "memo.wav", conversation_id=str(cid)).json()
    assert client.get(f"/conversations/{cid}").json()["document_ids"] == [doc["id"]]

    # Before the worker has run, the chat finds nothing (no chunks yet), and says so honestly.
    events = parse_sse(
        client.post("/ask", json={"question": "refund policy?", "conversation_id": cid}).text
    )
    assert events[0][1]["sources"] == []

    ingest_pending_video(client, FakeTranscriber())
    events = parse_sse(
        client.post(
            "/ask", json={"question": "refund policy thirty days", "conversation_id": cid}
        ).text
    )
    assert events[0][1]["sources"][0]["document_id"] == doc["id"]


def test_the_same_file_uploaded_into_a_second_chat_is_linked_not_duplicated(client, db):
    a = client.post("/conversations", json={}).json()["id"]
    b = client.post("/conversations", json={}).json()["id"]
    first = upload(client, M4A, "memo.m4a", conversation_id=str(a))
    second = upload(client, M4A, "copy.m4a", conversation_id=str(b))
    assert (first.status_code, second.status_code) == (202, 200)  # 200 = already uploaded
    assert second.json()["already_uploaded"] is True
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1
    assert client.get(f"/conversations/{b}").json()["document_ids"] == [first.json()["id"]]


def test_upload_into_an_unknown_chat_is_404_and_stores_nothing(client, db, uploads):
    assert upload(client, WAV, "memo.wav", conversation_id="999").status_code == 404
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert not uploads.exists() or list(uploads.iterdir()) == []
