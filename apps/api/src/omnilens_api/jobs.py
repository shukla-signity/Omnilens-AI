"""A job queue on a Postgres table (ADR 0021).

Lifecycle:  queued --claim--> running --complete--> done
                                 |--fail--> queued (retry, later) or failed (out of attempts)
                                 `--(worker died)--> requeue_stuck --> queued / failed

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


async def claim(conn: AsyncConnection, kinds: list[str] | None = None) -> Job | None:
    """Take the oldest runnable job, or return None. Commits immediately.

    FOR UPDATE locks the chosen row; SKIP LOCKED makes a second worker skip rows another
    worker is claiming right now instead of waiting for them. Two workers can therefore never
    get the same job, and neither blocks the other. The lock lasts only for this statement;
    afterwards `status = 'running'` plus `locked_at` is the lease.
    """
    row = (
        await conn.execute(
            text(
                """
                UPDATE jobs SET status = 'running', locked_at = now(), updated_at = now(),
                                attempts = attempts + 1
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
            {"kinds": kinds},
        )
    ).first()
    await conn.commit()
    return Job(**row._mapping) if row else None


async def complete(conn: AsyncConnection, job_id: int) -> None:
    await conn.execute(
        text(
            "UPDATE jobs SET status = 'done', locked_at = NULL, error = NULL, updated_at = now()"
            " WHERE id = :id AND status = 'running'"
        ),
        {"id": job_id},
    )
    await conn.commit()


async def fail(conn: AsyncConnection, job_id: int, error: str, permanent: bool = False) -> str:
    """Record a failed attempt. Returns the job's new status: 'queued' (will retry) or 'failed'.

    `permanent=True` skips the retries: some errors (a PDF with no text) will fail the same way
    every time, so retrying only wastes time and quota.
    """
    row = (
        await conn.execute(
            text("SELECT attempts, max_attempts FROM jobs WHERE id = :id AND status = 'running'"),
            {"id": job_id},
        )
    ).first()
    if row is None:
        await conn.rollback()
        return "unknown"
    final = permanent or row.attempts >= row.max_attempts
    await conn.execute(
        text(
            """
            UPDATE jobs SET status = :status, locked_at = NULL, error = :error,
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


async def requeue_stuck(conn: AsyncConnection, timeout_s: float) -> int:
    """Rescue jobs whose worker died (killed container, power cut) while they were running.

    A job `running` for longer than `timeout_s` is assumed abandoned: retry it, or mark it
    failed if it is out of attempts. `timeout_s` must exceed the slowest legitimate job,
    otherwise a healthy job gets run twice, which is why handlers must be idempotent.
    """
    result = await conn.execute(
        text(
            """
            UPDATE jobs SET
                status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
                error = 'worker stopped responding (lease expired)',
                locked_at = NULL, run_at = now(), updated_at = now()
            WHERE status = 'running' AND locked_at < now() - make_interval(secs => :timeout)
            """
        ),
        {"timeout": timeout_s},
    )
    await conn.commit()
    return result.rowcount
