"""The Postgres job queue (ADR 0021): claiming, retries, crash recovery, atomic enqueue."""

import asyncio
import os

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from omnilens_api import jobs


def run(fn):
    """Run `fn(conn)` (an async function) on a fresh connection to the test database."""

    async def _go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            async with engine.connect() as conn:
                return await fn(conn)
        finally:
            await engine.dispose()

    return asyncio.run(_go())


def row(db, job_id):
    return db.execute(
        "SELECT status, attempts, error, run_at > now() FROM jobs WHERE id = %s", (job_id,)
    ).fetchone()


def test_backoff_doubles_and_is_capped():
    assert [jobs.backoff_seconds(n) for n in (1, 2, 3)] == [5, 10, 20]
    assert jobs.backoff_seconds(50) == 300


def test_claim_returns_oldest_job_then_none(db):
    async def go(conn):
        a = await jobs.enqueue(conn, "ingest_pdf", {"document_id": 1})
        b = await jobs.enqueue(conn, "ingest_pdf", {"document_id": 2})
        await conn.commit()
        first = await jobs.claim(conn)
        second = await jobs.claim(conn)
        third = await jobs.claim(conn)
        return a, b, first, second, third

    a, b, first, second, third = run(go)
    assert (first.id, second.id, third) == (a, b, None)
    assert first.payload == {"document_id": 1}
    assert first.attempts == 1
    assert row(db, a)[0] == "running"


def test_enqueue_is_part_of_the_callers_transaction(db):
    async def go(conn):
        await jobs.enqueue(conn, "ingest_pdf", {})
        await conn.rollback()  # e.g. the document insert failed

    run(go)
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_claim_skips_a_row_another_worker_holds_locked(db):
    """The point of SKIP LOCKED: a locked job is skipped, not waited for."""
    a = db.execute("INSERT INTO jobs (kind) VALUES ('k') RETURNING id").fetchone()[0]
    b = db.execute("INSERT INTO jobs (kind) VALUES ('k') RETURNING id").fetchone()[0]

    with psycopg.connect(os.environ["DATABASE_URL"].replace("+psycopg", "")) as other:
        other.execute("SELECT id FROM jobs WHERE id = %s FOR UPDATE", (a,))  # held, uncommitted

        got = run(lambda conn: asyncio.wait_for(jobs.claim(conn), timeout=5))
        assert got.id == b  # skipped the locked job a, did not hang on it

        assert run(lambda conn: asyncio.wait_for(jobs.claim(conn), timeout=5)) is None


def test_two_workers_never_get_the_same_job(db):
    ids = [
        db.execute("INSERT INTO jobs (kind) VALUES ('k') RETURNING id").fetchone()[0]
        for _ in range(20)
    ]

    async def worker(engine):
        mine = []
        async with engine.connect() as conn:
            while (job := await jobs.claim(conn)) is not None:
                mine.append(job.id)
        return mine

    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            return await asyncio.gather(*(worker(engine) for _ in range(4)))
        finally:
            await engine.dispose()

    claimed = [i for part in asyncio.run(go()) for i in part]
    assert sorted(claimed) == sorted(ids)  # all claimed, none twice


def test_job_scheduled_in_the_future_is_not_claimed(db):
    db.execute("INSERT INTO jobs (kind, run_at) VALUES ('k', now() + interval '1 hour')")
    assert run(jobs.claim) is None


def test_claim_can_filter_by_kind(db):
    db.execute("INSERT INTO jobs (kind) VALUES ('ingest_video')")
    assert run(lambda c: jobs.claim(c, ["ingest_pdf"])) is None
    assert run(lambda c: jobs.claim(c, ["ingest_video"])).kind == "ingest_video"


def test_complete_marks_done(db):
    job_id = db.execute("INSERT INTO jobs (kind) VALUES ('k') RETURNING id").fetchone()[0]

    async def go(conn):
        job = await jobs.claim(conn)
        await jobs.complete(conn, job.id)

    run(go)
    assert row(db, job_id)[0] == "done"


def test_failure_retries_later_with_backoff_then_gives_up(db):
    job_id = db.execute(
        "INSERT INTO jobs (kind, max_attempts) VALUES ('k', 2) RETURNING id"
    ).fetchone()[0]

    async def attempt(conn):
        job = await jobs.claim(conn)
        return await jobs.fail(conn, job.id, "boom")

    assert run(attempt) == "queued"
    status, attempts, error, in_future = row(db, job_id)
    assert (status, attempts, error, in_future) == ("queued", 1, "boom", True)
    assert run(jobs.claim) is None  # still backing off

    db.execute("UPDATE jobs SET run_at = now() WHERE id = %s", (job_id,))  # time passes
    assert run(attempt) == "failed"  # attempt 2 of 2
    assert row(db, job_id)[:3] == ("failed", 2, "boom")


def test_requeue_stuck_rescues_dead_workers_jobs(db):
    stuck = db.execute(
        "INSERT INTO jobs (kind, status, attempts, locked_at) "
        "VALUES ('k', 'running', 1, now() - interval '1 hour') RETURNING id"
    ).fetchone()[0]
    exhausted = db.execute(
        "INSERT INTO jobs (kind, status, attempts, max_attempts, locked_at) "
        "VALUES ('k', 'running', 3, 3, now() - interval '1 hour') RETURNING id"
    ).fetchone()[0]
    healthy = db.execute(
        "INSERT INTO jobs (kind, status, attempts, locked_at) "
        "VALUES ('k', 'running', 1, now()) RETURNING id"
    ).fetchone()[0]

    assert run(lambda c: jobs.requeue_stuck(c, timeout_s=600)) == 2
    assert row(db, stuck)[0] == "queued"
    assert row(db, exhausted)[0] == "failed"
    assert row(db, healthy)[0] == "running"


@pytest.mark.parametrize("fn", ["complete", "fail"])
def test_finishing_a_job_that_is_not_running_changes_nothing(db, fn):
    job_id = db.execute("INSERT INTO jobs (kind) VALUES ('k') RETURNING id").fetchone()[0]
    args = (job_id,) if fn == "complete" else (job_id, "x")
    run(lambda c: getattr(jobs, fn)(c, *args))
    assert row(db, job_id)[0] == "queued"
