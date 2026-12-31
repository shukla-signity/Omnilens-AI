"""A job queue on a Postgres table (ADR 0021).

Lifecycle:  queued --claim--> running --complete--> done
                                 |--fail--> queued (retry, later) or failed (out of attempts)
                                 |--release--> queued (paused, not a failure)
                                 `--(worker died)--> recover --> queued / failed

Ownership: `claim` writes the worker's id in `locked_by`, and `heartbeat` keeps `locked_at`
fresh while the job runs. A job whose heartbeat stopped belongs to a dead worker and is given to
another one. Everything a worker does to a job afterwards first checks the job is still its own.

Every function is ONE SQL statement, so each is atomic by itself. Only `enqueue` leaves the
commit to the caller on purpose: that is what lets a document row and its job be saved in the
same transaction (both happen or neither does).
"""

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

BACKOFF_BASE_S = 5.0
BACKOFF_CAP_S = 300.0


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int  # includes the current attempt
    max_attempts: int


def backoff_seconds(attempts: int) -> float:
    """Wait before retry number `attempts`: 5 s, 10 s, 20 s ... capped at 5 min.

    Doubling gives a struggling dependency (a rate-limited API, a busy disk) room to
    recover instead of hammering it on a fixed beat.
    """
    return min(BACKOFF_BASE_S * 2 ** max(attempts - 1, 0), BACKOFF_CAP_S)


async def enqueue(
    conn: AsyncConnection, kind: str, payload: dict[str, Any], max_attempts: int = 3
) -> int:
    """Insert a job. Does NOT commit: the caller's transaction decides when it exists."""
    return (
        await conn.execute(
            text(
                """
                INSERT INTO jobs (kind, payload, max_attempts)
                VALUES (:kind, CAST(:payload AS jsonb), :max_attempts)
                RETURNING id
                """
            ),
            {"kind": kind, "payload": json.dumps(payload), "max_attempts": max_attempts},
        )
    ).scalar_one()


async def claim(
    conn: AsyncConnection, kinds: list[str] | None = None, worker_id: str | None = None
) -> Job | None:
    """Take the oldest runnable job, or return None. Commits immediately.

    FOR UPDATE locks the chosen row; SKIP LOCKED makes a second worker skip rows another
    worker is claiming right now instead of waiting for them. Two workers can therefore never
    get the same job, and neither blocks the other. The lock lasts only for this statement;
    afterwards `status = 'running'` plus `locked_at` and `locked_by` is the lease.
    """
    row = (
        await conn.execute(
            text(
                """
                UPDATE jobs SET status = 'running', locked_at = now(), updated_at = now(),
                                attempts = attempts + 1, locked_by = :worker_id
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE status = 'queued' AND run_at <= now()
                      AND (CAST(:kinds AS text[]) IS NULL OR kind = ANY(CAST(:kinds AS text[])))
                    ORDER BY run_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                RETURNING id, kind, payload, attempts, max_attempts
                """
            ),
            {"kinds": kinds, "worker_id": worker_id},
        )
    ).first()
    await conn.commit()
    return Job(**row._mapping) if row else None


async def waiting(conn: AsyncConnection, kinds: list[str]) -> bool:
    """Is there a job of these kinds that could start right now? Claims nothing."""
    found = await conn.execute(
        text(
            "SELECT 1 FROM jobs WHERE status = 'queued' AND run_at <= now()"
            " AND kind = ANY(CAST(:kinds AS text[])) LIMIT 1"
        ),
        {"kinds": kinds},
    )
    result = found.first() is not None
    await conn.rollback()  # nothing to save; do not leave a transaction open
    return result


async def heartbeat(conn: AsyncConnection, job_id: int, worker_id: str | None) -> bool:
    """Say "still alive". False = the job is no longer ours (the lease expired): stop working."""
    result = await conn.execute(
        text(
            "UPDATE jobs SET locked_at = now() WHERE id = :id AND status = 'running'"
            " AND locked_by IS NOT DISTINCT FROM :worker_id"
        ),
        {"id": job_id, "worker_id": worker_id},
    )
    await conn.commit()
    return result.rowcount == 1


async def progressed(conn: AsyncConnection, job_id: int, worker_id: str | None) -> None:
    """Part of the job is saved for good, so start counting attempts again.

    Attempts exist to stop a job that never gets anywhere. Without this, a 6-hour PDF on a
    laptop that sleeps three times would be given up on, although every run moved it forward.
    """
    await conn.execute(
        text(
            "UPDATE jobs SET attempts = 1, payload = payload - 'deferrals', updated_at = now()"
            " WHERE id = :id"
            " AND status = 'running' AND locked_by IS NOT DISTINCT FROM :worker_id"
        ),
        {"id": job_id, "worker_id": worker_id},
    )
    await conn.commit()


async def release(conn: AsyncConnection, job_id: int, worker_id: str | None) -> None:
    """Put a paused job back in line, behind the jobs already waiting. Not a failed attempt."""
    await conn.execute(
        text(
            "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL,"
            " run_at = now(), attempts = greatest(attempts - 1, 0), updated_at = now()"
            " WHERE id = :id AND status = 'running' AND locked_by IS NOT DISTINCT FROM :worker_id"
        ),
        {"id": job_id, "worker_id": worker_id},
    )
    await conn.commit()


async def defer(
    conn: AsyncConnection, job_id: int, worker_id: str | None, delay_s: float, error: str
) -> None:
    """Run it again later, without using up an attempt: nothing is wrong with the job, something
    it needs (the LLM's free-tier quota) is not available yet. `payload.deferrals` counts the
    waits since the last progress, so that it can't wait for ever."""
    await conn.execute(
        text(
            """
            UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, error = :error,
                attempts = greatest(attempts - 1, 0),
                payload = jsonb_set(payload, '{deferrals}',
                    to_jsonb(coalesce((payload->>'deferrals')::int, 0) + 1)),
                run_at = now() + make_interval(secs => :delay), updated_at = now()
            WHERE id = :id AND status = 'running' AND locked_by IS NOT DISTINCT FROM :worker_id
            """
        ),
        {"id": job_id, "worker_id": worker_id, "delay": delay_s, "error": error[:2000]},
    )
    await conn.commit()


async def lease_expired(conn: AsyncConnection, worker_id: str, timeout_s: float) -> bool:
    """Has this worker's running job gone without a heartbeat for too long?"""
    found = await conn.execute(
        text(
            "SELECT 1 FROM jobs WHERE status = 'running' AND locked_by = :worker_id"
            " AND locked_at < now() - make_interval(secs => CAST(:timeout AS float8))"
        ),
        {"worker_id": worker_id, "timeout": timeout_s},
    )
    result = found.first() is not None
    await conn.rollback()
    return result


async def complete(conn: AsyncConnection, job_id: int, worker_id: str | None = None) -> None:
    await conn.execute(
        text(
            "UPDATE jobs SET status = 'done', locked_at = NULL, locked_by = NULL, error = NULL,"
            " updated_at = now() WHERE id = :id AND status = 'running'"
            " AND locked_by IS NOT DISTINCT FROM :worker_id"
        ),
        {"id": job_id, "worker_id": worker_id},
    )
    await conn.commit()


async def fail(
    conn: AsyncConnection,
    job_id: int,
    error: str,
    permanent: bool = False,
    worker_id: str | None = None,
) -> str:
    """Record a failed attempt. Returns the job's new status: 'queued' (will retry) or 'failed',
    or 'unknown' when the job is not ours (any more) and nothing was changed.

    `permanent=True` skips the retries: some errors (a PDF with no text) will fail the same way
    every time, so retrying only wastes time and quota.
    """
    row = (
        await conn.execute(
            text(
                "SELECT attempts, max_attempts FROM jobs WHERE id = :id AND status = 'running'"
                " AND locked_by IS NOT DISTINCT FROM :worker_id FOR UPDATE"
            ),
            {"id": job_id, "worker_id": worker_id},
        )
    ).first()
    if row is None:
        await conn.rollback()
        return "unknown"
    final = permanent or row.attempts >= row.max_attempts
    await conn.execute(
        text(
            """
            UPDATE jobs SET status = :status, locked_at = NULL, locked_by = NULL, error = :error,
                            run_at = now() + make_interval(secs => :delay), updated_at = now()
            WHERE id = :id
            """
        ),
        {
            "id": job_id,
            "status": "failed" if final else "queued",
            "error": error[:2000],
            "delay": 0.0 if final else backoff_seconds(row.attempts),
        },
    )
    await conn.commit()
    return "failed" if final else "queued"


async def purge_done(conn: AsyncConnection, keep_days: int = 7) -> int:
    """Delete finished jobs after a week. Failed ones stay: they say what went wrong."""
    result = await conn.execute(
        text(
            "DELETE FROM jobs WHERE status = 'done'"
            " AND updated_at < now() - make_interval(days => :days)"
        ),
        {"days": keep_days},
    )
    await conn.commit()
    return result.rowcount


async def requeue_stuck(conn: AsyncConnection, timeout_s: float) -> int:
    """Rescue jobs whose worker died (killed container, power cut) while they were running.

    A job `running` with no heartbeat for `timeout_s` is assumed abandoned. A worker that was
    only frozen (a sleeping laptop) may still wake up and finish it, which is why handlers must
    be idempotent.
    """
    return await _recover(conn, "worker stopped responding (lease expired)", timeout_s=timeout_s)


async def recover_from(
    conn: AsyncConnection, worker_id: str, error: str, count_attempt: bool = True
) -> int:
    """The same, at once, for a worker we KNOW is dead: its supervisor saw it exit."""
    return await _recover(conn, error, worker_id=worker_id, count_attempt=count_attempt)


async def _recover(
    conn: AsyncConnection,
    error: str,
    timeout_s: float | None = None,
    worker_id: str | None = None,
    count_attempt: bool = True,
) -> int:
    """Retry the matching jobs, or mark them failed if they are out of attempts. Their documents
    change in the same statement: otherwise one would show "processing" forever."""
    recovered = await conn.execute(
        text(
            """
            WITH dead AS (
                UPDATE jobs SET
                    status = CASE WHEN :count AND attempts >= max_attempts
                                  THEN 'failed' ELSE 'queued' END,
                    attempts = CASE WHEN :count THEN attempts ELSE greatest(attempts - 1, 0) END,
                    error = :error, locked_at = NULL, locked_by = NULL,
                    run_at = now(), updated_at = now()
                WHERE status = 'running'
                  AND (locked_by = CAST(:worker_id AS text)
                       OR locked_at < now() - make_interval(secs => CAST(:timeout AS float8)))
                RETURNING status, payload
            ), docs AS (
                UPDATE documents d SET
                    status = dead.status,
                    error = CASE WHEN dead.status = 'failed' THEN :error END
                FROM dead
                WHERE d.id = (dead.payload->>'document_id')::bigint AND d.status = 'processing'
            )
            SELECT count(*) FROM dead
            """
        ),
        {"count": count_attempt, "error": error, "worker_id": worker_id, "timeout": timeout_s},
    )
    count = recovered.scalar_one()
    await conn.commit()
    return count
