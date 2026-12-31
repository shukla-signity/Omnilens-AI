"""Second group of audit fixes (plan items A6-A10, A12 and B5): failures the app should survive."""

import asyncio
import os
import sys

import numpy as np
import psycopg
import pytest
from fakes import FakeEmbedder, FakeLLM
from helpers import ingest_pending, ingest_pending_video, make_mp4, upload, upload_and_ingest
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine
from test_worker import TEXT, doc_row, make_doc

from omnilens_api import supervisor, worker
from omnilens_api.ingest import pipeline, vision
from omnilens_api.ingest.layout import Block
from omnilens_api.ingest.transcribe import SAMPLE_RATE, Piece, Segment, WhisperTranscriber
from omnilens_api.llm.base import RateLimited
from omnilens_api.llm.gemini import GeminiProvider
from omnilens_api.prompting import NO_DOCUMENTS_ANSWER, NO_MATCH_ANSWER


def with_engine(fn):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            return await fn(engine)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def version(client, doc_id, data):
    return client.post(
        f"/documents/{doc_id}/versions", files={"file": ("v.pdf", data, "application/pdf")}
    )


# --- A6: versions ----------------------------------------------------------------------------


def test_no_new_version_while_the_previous_one_is_not_ready(client, db):
    doc_id = upload(client, make_pdf([TEXT])).json()["id"]
    resp = version(client, doc_id, make_pdf(["something else"]))
    assert resp.status_code == 409 and "still being processed" in resp.json()["detail"]

    db.execute("UPDATE documents SET status = 'failed'")
    resp = version(client, doc_id, make_pdf(["something else"]))
    assert resp.status_code == 409 and "failed" in resp.json()["detail"]


def test_the_database_allows_one_successor_per_document(client, db):
    doc_id = upload(client, make_pdf([TEXT])).json()["id"]
    sql = "INSERT INTO documents (filename, sha256, version_of, user_id) VALUES ('v', %s, %s, 1)"
    db.execute(sql, ("a" * 64, doc_id))
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.execute(sql, ("b" * 64, doc_id))


# --- A7 + B5: a worker that keeps crashing, or hangs -----------------------------------------


def test_the_pause_after_repeated_crashes_doubles_up_to_a_cap():
    assert [supervisor.crash_pause(n) for n in (1, 2, 3)] == [5, 10, 20]
    assert supervisor.crash_pause(30) == supervisor.MAX_BACKOFF_S


def test_a_crash_looping_worker_makes_the_container_unhealthy(db, uploads, tmp_path, monkeypatch):
    make_doc(db, uploads, make_pdf([TEXT]))
    monkeypatch.setattr(supervisor, "RETRY_S", 0.01)
    health = supervisor.Health(tmp_path / "alive")
    health.tick()
    assert (tmp_path / "alive").exists()

    async def go(engine):
        stop = asyncio.Event()
        command = (sys.executable, "-c", "raise SystemExit(1)")
        task = asyncio.create_task(
            supervisor.supervise(engine, ["ingest_pdf"], stop, health, command)
        )
        async with asyncio.timeout(20):
            while health.crashes < supervisor.UNHEALTHY_AFTER:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        stop.set()
        await task

    with_engine(go)
    (tmp_path / "alive").unlink()
    health.tick()
    assert not (tmp_path / "alive").exists()


def test_a_hung_worker_is_killed_and_its_job_retried(db, uploads, monkeypatch):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    monkeypatch.setattr(supervisor, "CHILD_CHECK_S", 0.1)
    monkeypatch.setattr(supervisor, "LEASE_TIMEOUT_S", 0.3)
    claim_then_hang = (
        "import asyncio, os, time\n"
        "from omnilens_api import jobs\n"
        "from omnilens_api.db import make_engine\n"
        "async def claim():\n"
        "    engine = make_engine(os.environ['DATABASE_URL'])\n"
        "    async with engine.connect() as c:\n"
        "        await jobs.claim(c, None, os.environ['WORKER_ID'])\n"
        "    await engine.dispose()\n"
        "asyncio.run(claim())\n"
        "time.sleep(60)\n"
    )

    async def go(engine):
        command = (sys.executable, "-c", claim_then_hang)
        async with asyncio.timeout(20):
            return await supervisor.run_worker(engine, asyncio.Event(), command)

    result = with_engine(go)
    assert result.code == -9 and result.rescued == 1
    row = db.execute("SELECT status, attempts, error FROM jobs").fetchone()
    assert row[:2] == ("queued", 1) and "stopped responding" in row[2]
    assert doc_row(db, doc_id)[0] == "queued"


# --- A8: the free-tier rate limit ------------------------------------------------------------


def test_a_short_rate_limit_is_waited_out(monkeypatch):
    llm = FakeLLM()
    llm.image_replies = [RateLimited(0), "A chart."]
    blocks = [Block(page_number=1, kind="figure", text="", bbox=None, image=b"png")]
    out, stats = asyncio.run(vision.describe_blocks(blocks, llm, 5))
    assert [b.text for b in out] == ["A chart."] and stats.failed == 0


def test_a_long_rate_limit_is_not_waited_out_in_the_worker():
    llm = FakeLLM()
    llm.image_replies = [RateLimited(3600)]
    blocks = [Block(page_number=1, kind="figure", text="", bbox=None, image=b"png")]
    with pytest.raises(RateLimited):
        asyncio.run(vision.describe_blocks(blocks, llm, 5))
    assert len(llm.image_calls) == 1


def run_limited_job(db, uploads, monkeypatch):
    async def limited(ctx, conn, job):
        raise RateLimited(120)

    monkeypatch.setitem(worker.HANDLERS, "ingest_pdf", limited)

    async def go(engine):
        return await worker.run_once(worker.Context(engine, FakeEmbedder(), uploads))

    assert with_engine(go)


def test_a_rate_limited_job_waits_without_using_an_attempt(db, uploads, monkeypatch):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_limited_job(db, uploads, monkeypatch)
    status, attempts, waits, later = db.execute(
        "SELECT status, attempts, (payload->>'deferrals')::int, run_at > now() + interval '100 s'"
        " FROM jobs"
    ).fetchone()
    assert (status, attempts, waits, later) == ("queued", 0, 1, True)
    status, error, _ = doc_row(db, doc_id)
    assert status == "queued" and "free limit" in error


def test_a_job_rate_limited_for_too_long_fails(db, uploads, monkeypatch):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    db.execute(
        "UPDATE jobs SET payload = payload || jsonb_build_object('deferrals', %s::int)",
        (worker.MAX_DEFERRALS,),
    )
    run_limited_job(db, uploads, monkeypatch)
    status, error, _ = doc_row(db, doc_id)
    assert status == "failed" and "limit" in error


def test_gemini_429_becomes_rate_limited_with_the_delay_it_asks_for():
    from types import SimpleNamespace as NS

    from google.genai import errors

    body = {"error": {"code": 429, "details": [{"@type": "x.RetryInfo", "retryDelay": "37s"}]}}

    async def refuse(**kwargs):
        raise errors.ClientError(429, body)

    client = NS(aio=NS(models=NS(generate_content=refuse, generate_content_stream=refuse)))
    llm = GeminiProvider("k", "m", client)
    with pytest.raises(RateLimited) as caught:
        asyncio.run(llm.describe_image(b"x", "p"))
    assert caught.value.retry_after == 37

    async def consume():
        return [t async for t in llm.stream("s", "u")]

    with pytest.raises(RateLimited):
        asyncio.run(consume())


def test_ask_says_when_the_quota_is_used_up(make_client):
    client = make_client(llm=FakeLLM(["x"], fail_after=0, error=RateLimited(30)))
    upload_and_ingest(client, make_pdf([TEXT]))
    assert "free limit" in client.post("/ask", json={"question": "what"}).text


# --- A9: long recordings ---------------------------------------------------------------------


class TwoPieces:
    """Transcribes 'two pieces'; can die after the first."""

    def __init__(self, die: bool = False):
        self.die, self.starts = die, []

    def pieces(self, path, start_s=0.0, language=None):
        self.starts.append((start_s, language))
        if start_s == 0:
            yield Piece(600.0, "en", [Segment(1, 2, "The first piece.")], last=False)
            if self.die:
                raise RuntimeError("laptop went to sleep")
        yield Piece(700.0, "en", [Segment(601, 602, "The second piece.")], last=True)


def test_a_recording_resumes_after_its_last_saved_piece(client, db):
    doc_id = client.post(
        "/documents", files={"file": ("talk.mp4", make_mp4(), "video/mp4")}
    ).json()["id"]
    first = TwoPieces(die=True)
    ingest_pending_video(client, first)
    assert db.execute("SELECT count(*) FROM ingest_slices").fetchone()[0] == 1

    db.execute("UPDATE jobs SET run_at = now()")
    second = TwoPieces()
    ingest_pending_video(client, second)
    assert second.starts == [(600.0, "en")]
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["duration_s"]) == ("ready", 700.0)
    lines = client.get(f"/documents/{doc_id}/transcript").json()
    assert [line["text"] for line in lines] == ["The first piece.", "The second piece."]
    assert db.execute("SELECT count(*) FROM ingest_runs").fetchone()[0] == 0


def test_decoding_from_the_middle_gives_the_same_pieces():
    from pathlib import Path
    from types import SimpleNamespace as NS

    class Model:
        def __init__(self):
            self.lengths = []

        def transcribe(self, audio, **kwargs):
            self.lengths.append(len(audio))
            return iter([]), NS(language="en")

    def decode(path):  # 25 minutes, arriving one minute at a time
        for _ in range(25):
            yield np.zeros(60 * SAMPLE_RATE, dtype=np.float32)

    whole, resumed = Model(), Model()
    pieces = list(WhisperTranscriber(whole, decode).pieces(Path("x")))
    rest = list(WhisperTranscriber(resumed, decode).pieces(Path("x"), pieces[0].end_s))
    assert [p.last for p in pieces] == [False, False, True]
    assert [p.end_s for p in rest] == [p.end_s for p in pieces[1:]]
    assert resumed.lengths == whole.lengths[1:]
    assert pieces[-1].end_s == 1500


# --- A10: large documents --------------------------------------------------------------------


def test_chunks_are_embedded_and_saved_in_batches(client, db, uploads, monkeypatch):
    monkeypatch.setattr(pipeline, "EMBED_BATCH", 2)
    sizes = []

    class Spy(FakeEmbedder):
        def embed_passages(self, texts):
            sizes.append(len(texts))
            return super().embed_passages(texts)

    upload(client, make_pdf([f"Page number {i} talks about topic {i}." for i in range(5)]))

    async def go(engine):
        await worker.run_once(worker.Context(engine, Spy(), uploads))

    with_engine(go)
    assert max(sizes) == 2
    rows = db.execute("SELECT chunk_index FROM chunks ORDER BY chunk_index").fetchall()
    assert [r[0] for r in rows] == list(range(sum(sizes)))


# --- A12: small things -----------------------------------------------------------------------


@pytest.mark.parametrize("question", ["   ", "\x00\x00", " \n\t"])
def test_a_blank_question_is_refused(make_client, question):
    client = make_client(llm=FakeLLM())
    assert client.post("/ask", json={"question": question}).status_code == 422


def test_a_pdf_marker_inside_another_file_does_not_make_it_a_pdf(client):
    resp = client.post("/documents", files={"file": ("x.mp4", make_mp4(b"%PDF-1.7"), "video/mp4")})
    assert resp.json()["media_type"] == "video"


def test_the_original_file_is_never_sniffed_by_the_browser(client):
    doc_id = upload(client, make_pdf([TEXT])).json()["id"]
    assert client.get(f"/documents/{doc_id}/file").headers["x-content-type-options"] == "nosniff"


def test_an_unexpected_error_is_not_shown_to_the_user(client, db, monkeypatch):
    async def explode(ctx, conn, job):
        raise KeyError("SELECT secret FROM internals")

    monkeypatch.setitem(worker.HANDLERS, "ingest_pdf", explode)
    doc_id = upload(client, make_pdf([TEXT])).json()["id"]
    db.execute("UPDATE jobs SET max_attempts = 1")
    ingest_pending(client)
    error = client.get(f"/documents/{doc_id}").json()["error"]
    assert "secret" not in error and "KeyError" in error
    assert "secret" in db.execute("SELECT error FROM jobs").fetchone()[0]


def test_an_unknown_job_kind_is_not_retried(db, uploads):
    db.execute("INSERT INTO jobs (kind, payload) VALUES ('mystery', '{}')")

    async def go(engine):
        ctx = worker.Context(engine, FakeEmbedder(), uploads, kinds=["mystery"])
        await worker.run_once(ctx)

    with_engine(go)
    assert db.execute("SELECT status FROM jobs").fetchone()[0] == "failed"


def test_no_match_is_not_reported_as_no_documents(make_client):
    client = make_client(llm=FakeLLM())
    body = {"question": "zebra", "mode": "keyword"}
    assert NO_DOCUMENTS_ANSWER in client.post("/ask", json=body).text
    upload_and_ingest(client, make_pdf([TEXT]))
    assert NO_MATCH_ANSWER in client.post("/ask", json=body).text
