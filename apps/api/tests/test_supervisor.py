"""The supervisor (ADR 0038): starts workers, notices how they die, stays light."""

import asyncio
import os
import subprocess
import sys

from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine
from test_worker import TEXT, doc_row, make_doc

from omnilens_api import supervisor, worker

# A stand-in for worker.py: claims a job like the real one, then does what the test asks.
CHILD = """
import asyncio, os, signal, sys, time
from omnilens_api import jobs
from omnilens_api.db import make_engine

async def claim():
    engine = make_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as conn:
        job = await jobs.claim(conn, None, os.environ["WORKER_ID"])
        await conn.execute(__import__("sqlalchemy").text("UPDATE documents SET status='processing'"))
        await conn.commit()
        if sys.argv[1] == "ok":
            await jobs.complete(conn, job.id, os.environ["WORKER_ID"])
    await engine.dispose()

if sys.argv[1] == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
asyncio.run(claim())
if sys.argv[1] == "oom":
    os.kill(os.getpid(), signal.SIGKILL)
if sys.argv[1] == "stubborn":
    time.sleep(60)
"""  # noqa: E501


def run_child(mode: str, stop_when=None, grace_s: float = 5) -> int:
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        stop = asyncio.Event()

        async def stopper():
            while not stop_when():  # noqa: ASYNC110 - polls the database
                await asyncio.sleep(0.05)
            stop.set()

        task = asyncio.create_task(stopper()) if stop_when else None
        try:
            command = (sys.executable, "-c", CHILD, mode)
            result = await asyncio.wait_for(
                supervisor.run_worker(engine, stop, command, grace_s=grace_s), 30
            )
            return result.code
        finally:
            if task:
                task.cancel()
            await engine.dispose()

    return asyncio.run(go())


def job(db):
    return db.execute("SELECT status, attempts, locked_by, error FROM jobs").fetchone()


def test_a_clean_exit_changes_nothing(db, uploads):
    make_doc(db, uploads, make_pdf([TEXT]))
    assert run_child("ok") == 0
    assert job(db)[:3] == ("done", 1, None)


def test_out_of_memory_kill_retries_then_tells_the_user(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    db.execute("UPDATE jobs SET max_attempts = 2")
    assert run_child("oom") == -9
    assert job(db)[:3] == ("queued", 1, None) and doc_row(db, doc_id)[0] == "queued"
    assert run_child("oom") == -9
    status, error, _ = doc_row(db, doc_id)
    assert status == "failed" and "out of memory" in error


def test_shutdown_kills_a_busy_worker_and_the_job_loses_no_attempt(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    code = run_child("stubborn", stop_when=lambda: job(db)[0] == "running", grace_s=0.3)
    assert code == -9
    assert job(db)[:3] == ("queued", 0, None)
    assert doc_row(db, doc_id)[0] == "queued"


def test_the_real_worker_process_ingests_nothing_and_exits_when_idle(db):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            result = await supervisor.run_worker(
                engine, asyncio.Event(), env={"MODEL_IDLE_SECONDS": "0"}
            )
            return result.code
        finally:
            await engine.dispose()

    assert asyncio.run(go()) == 0


def test_the_supervisor_never_imports_the_heavy_libraries():
    code = (
        "import sys, omnilens_api.supervisor\n"
        "heavy = {'torch', 'docling', 'fastembed', 'onnxruntime', 'faster_whisper', 'google.genai',"
        " 'omnilens_api.worker', 'omnilens_api.ingest.pipeline'}\n"
        "print(sorted(heavy & set(sys.modules)))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)  # noqa: S603
    assert out.stdout.strip() == "[]"


def test_both_sides_agree_on_the_lease():
    assert supervisor.LEASE_TIMEOUT_S == worker.LEASE_TIMEOUT_S
    assert worker.HEARTBEAT_S * 3 < worker.LEASE_TIMEOUT_S
