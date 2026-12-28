"""Job ownership (ADR 0038): heartbeats, lost leases, and what happens when a worker dies."""

import asyncio
import os

import pytest
from fakes import FakeEmbedder
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine
from test_jobs import run
from test_worker import TEXT, doc_row, make_doc

from omnilens_api import jobs, worker


def job_row(db):
    return db.execute("SELECT status, attempts, locked_by FROM jobs").fetchone()


def with_engine(fn):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            return await fn(engine)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def add_running_job(db, worker_id="w1", age_s=0, attempts=1) -> None:
    db.execute(
        "INSERT INTO jobs (kind, status, attempts, locked_by, locked_at)"
        " VALUES ('k', 'running', %s, %s, now() - make_interval(secs => %s))",
        (attempts, worker_id, age_s),
    )


def test_claim_records_the_owner_and_complete_clears_it(db):
    db.execute("INSERT INTO jobs (kind) VALUES ('k')")
    job = run(lambda c: jobs.claim(c, ["k"], "w1"))
    assert job_row(db) == ("running", 1, "w1")
    run(lambda c: jobs.complete(c, job.id, "w1"))
    assert job_row(db) == ("done", 1, None)


def test_heartbeat_keeps_a_long_job_from_being_requeued(db):
    add_running_job(db, age_s=3600)
    assert run(lambda c: jobs.heartbeat(c, 1, "w1")) is True
    assert run(lambda c: jobs.requeue_stuck(c, 120)) == 0
    assert job_row(db)[0] == "running"


@pytest.mark.parametrize(
    "act",
    [
        lambda c: jobs.heartbeat(c, 1, "old"),
        lambda c: jobs.complete(c, 1, "old"),
        lambda c: jobs.fail(c, 1, "boom", worker_id="old"),
        lambda c: jobs.release(c, 1, "old"),
        lambda c: jobs.progressed(c, 1, "old"),
    ],
)
def test_a_worker_that_lost_the_job_cannot_touch_it(db, act):
    add_running_job(db, worker_id="new", attempts=2)
    assert not run(act) or run(act) == "unknown"
    assert job_row(db) == ("running", 2, "new")


def test_release_is_not_a_failed_attempt_and_goes_behind_waiting_jobs(db):
    add_running_job(db)
    db.execute("INSERT INTO jobs (kind) VALUES ('k')")
    run(lambda c: jobs.release(c, 1, "w1"))
    assert db.execute("SELECT status, attempts FROM jobs WHERE id = 1").fetchone() == ("queued", 0)
    assert run(lambda c: jobs.claim(c, ["k"], "w2")).id == 2


@pytest.mark.parametrize("attempts, expected", [(1, "queued"), (3, "failed")])
def test_a_dead_workers_document_does_not_stay_processing(db, uploads, attempts, expected):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    db.execute("UPDATE documents SET status = 'processing'")
    db.execute(
        "UPDATE jobs SET status = 'running', attempts = %s, locked_by = 'w1', locked_at = now()",
        (attempts,),
    )
    assert run(lambda c: jobs.recover_from(c, "someone-else", "x")) == 0
    assert run(lambda c: jobs.recover_from(c, "w1", "out of memory")) == 1
    assert job_row(db) == (expected, attempts, None)
    error = "out of memory" if expected == "failed" else None
    assert doc_row(db, doc_id)[:2] == (expected, error)


def test_the_worker_sends_heartbeats_while_a_job_runs(db, uploads, monkeypatch):
    monkeypatch.setattr(worker, "HEARTBEAT_S", 0.02)
    make_doc(db, uploads, make_pdf([TEXT]))

    async def slow(ctx, conn, job):
        db.execute("UPDATE jobs SET locked_at = now() - interval '1 hour'")
        await asyncio.sleep(0.5)

    monkeypatch.setitem(worker.HANDLERS, "ingest_pdf", slow)
    age = "SELECT extract(epoch FROM updated_at - locked_at) FROM jobs"

    async def go(engine):
        ctx = worker.Context(engine, FakeEmbedder(), uploads, worker_id="w1")
        task = asyncio.create_task(worker.run_once(ctx))
        await asyncio.sleep(0.4)
        fresh = db.execute(age).fetchone()[0]
        await task
        return fresh

    assert with_engine(go) < 60  # was an hour old: a heartbeat renewed it
    assert job_row(db)[0] == "done"


def test_a_worker_that_lost_its_lease_stops_and_changes_nothing(db, uploads, monkeypatch):
    monkeypatch.setattr(worker, "HEARTBEAT_S", 0.02)
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))

    async def stolen(ctx, conn, job):
        db.execute("UPDATE documents SET status = 'processing'")
        db.execute("UPDATE jobs SET locked_by = 'other'")
        await asyncio.sleep(30)

    monkeypatch.setitem(worker.HANDLERS, "ingest_pdf", stolen)

    async def go(engine):
        ctx = worker.Context(engine, FakeEmbedder(), uploads, worker_id="w1")
        with pytest.raises(worker.LeaseLost):
            await asyncio.wait_for(worker.run_once(ctx), 10)

    with_engine(go)
    assert job_row(db) == ("running", 1, "other")
    assert doc_row(db, doc_id)[0] == "processing"


def test_a_failed_model_load_is_a_normal_failed_attempt_and_is_tried_again(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    loads = []

    async def prepare(ctx):
        loads.append(1)
        if len(loads) == 1:
            raise RuntimeError("download failed")
        ctx.embedder, ctx.prepare = FakeEmbedder(), None

    async def go(engine):
        ctx = worker.Context(engine, None, uploads, prepare=prepare)
        await worker.run_once(ctx)
        assert doc_row(db, doc_id)[0] == "queued"
        db.execute("UPDATE jobs SET run_at = now()")
        await worker.run_once(ctx)

    with_engine(go)
    assert doc_row(db, doc_id)[0] == "ready" and len(loads) == 2


def test_a_worker_exits_when_idle_and_takes_only_its_own_kinds(db, uploads):
    make_doc(db, uploads, make_pdf([TEXT]))

    async def go(engine):
        ctx = worker.Context(engine, FakeEmbedder(), uploads, kinds=["ingest_video"])
        await asyncio.wait_for(worker.work_until_idle(ctx, 0), 10)

    with_engine(go)
    assert job_row(db)[0] == "queued"  # the PDF was left for the PDF worker
