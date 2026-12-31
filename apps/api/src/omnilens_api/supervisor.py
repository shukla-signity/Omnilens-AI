"""Starts a worker process when there is work: `python -m omnilens_api.supervisor` (ADR 0038).

This small process is what stays running all day. It watches the `jobs` table and starts
worker.py when a job is waiting; the worker loads the models and exits when it runs out of work.

It must stay light, so it imports nothing that leads to a model library: no pipeline, no
embeddings, no worker. A test checks that.
"""

import asyncio
import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from omnilens_api import jobs
from omnilens_api.config import database_url, worker_kinds
from omnilens_api.db import make_engine

log = logging.getLogger("omnilens.supervisor")

POLL_INTERVAL_S = 1.0
RETRY_S = 5.0  # pause after a crashed worker or a database error, so we never spin
MAX_BACKOFF_S = 300.0
# A worker that keeps dying before it even holds a job (bad settings, a broken install) is
# restarted less and less often, and after this many in a row we report unhealthy.
UNHEALTHY_AFTER = 3
# The healthcheck (compose.yaml) wants this file to have been touched in the last minute.
ALIVE_FILE = Path(os.environ.get("SUPERVISOR_ALIVE_FILE", "/tmp/supervisor-alive"))  # noqa: S108
TICK_S = 5.0
HUNG_S = 60.0  # no tick for this long = our own event loop is stuck: exit, Docker restarts us
CHILD_CHECK_S = 30.0  # how often we look whether the running worker still renews its lease
HUNG_STRIKES = 3  # this many expired looks in a row: after a laptop sleep it gets time to renew
STUCK_CHECK_S = 30.0
LEASE_TIMEOUT_S = 120.0  # same as worker.LEASE_TIMEOUT_S (importing it would load the pipeline)
# On shutdown the worker gets this long to reach the end of its job or batch. Compose's
# stop_grace_period must be longer, or Docker kills us before we can put the job back.
STOP_GRACE_S = 45.0
WORKER_COMMAND = (sys.executable, "-m", "omnilens_api.worker")


def exit_reason(code: int) -> str:
    """What to tell the user about a worker that died. A negative code is the signal number."""
    if code == -signal.SIGKILL:
        # Nobody else sends SIGKILL here: it is the kernel enforcing the memory limit.
        return "Processing ran out of memory. Try a smaller file or raise the worker's memory limit"
    return f"The worker process crashed (exit code {code})"


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but wake immediately on shutdown."""
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        pass


def crash_pause(crashes: int) -> float:
    """5, 10, 20 ... seconds, up to five minutes."""
    return min(RETRY_S * 2 ** min(crashes - 1, 16), MAX_BACKOFF_S)


class Health:
    """Proof of life for the healthcheck and the watchdog."""

    def __init__(self, path: Path = ALIVE_FILE) -> None:
        self.path = path
        self.crashes = 0  # workers in a row that died before holding a job
        self.ticked = time.monotonic()

    def tick(self) -> None:
        self.ticked = time.monotonic()
        if self.crashes < UNHEALTHY_AFTER:  # crash looping: let the file go stale
            self.path.touch()

    async def keep_ticking(self) -> None:
        while True:
            self.tick()
            await asyncio.sleep(TICK_S)


def _watchdog(health: Health) -> None:
    """A thread, because a stuck event loop can't notice anything about itself. Plain Docker
    restarts a container that exits, never one that is only "unhealthy"."""
    while True:
        time.sleep(TICK_S)
        if time.monotonic() - health.ticked > HUNG_S:
            log.error("the supervisor is stuck: exiting so that it gets restarted")
            os._exit(1)


class WorkerExit(NamedTuple):
    code: int
    rescued: int  # jobs it was holding when it died


async def run_worker(
    engine: AsyncEngine,
    stop: asyncio.Event,
    command: Sequence[str] = WORKER_COMMAND,
    env: dict[str, str] | None = None,
    grace_s: float = STOP_GRACE_S,
) -> WorkerExit:
    """Start one worker, wait until it exits, and rescue its job if it died or hung."""
    worker_id = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    child = await asyncio.create_subprocess_exec(
        *command, env={**os.environ, **(env or {}), "WORKER_ID": worker_id}
    )
    log.info("started worker %s (pid %s)", worker_id, child.pid)
    exited = asyncio.create_task(child.wait())
    stopping = asyncio.create_task(stop.wait())
    strikes = 0
    hung = False
    while not (exited.done() or stopping.done()):
        done, _ = await asyncio.wait(
            {exited, stopping}, timeout=CHILD_CHECK_S, return_when=asyncio.FIRST_COMPLETED
        )
        if done:
            break
        try:
            async with engine.connect() as conn:
                expired = await jobs.lease_expired(conn, worker_id, LEASE_TIMEOUT_S)
        except (SQLAlchemyError, OSError):  # can't tell while the database is away
            expired = False
        strikes = strikes + 1 if expired else 0
        if strikes >= HUNG_STRIKES:
            log.warning("worker %s stopped responding: killing it", worker_id)
            hung = True
            child.kill()
            break
    stopping.cancel()
    asked_to_stop = not exited.done() and not hung
    if asked_to_stop:
        child.terminate()
        try:
            await asyncio.wait_for(asyncio.shield(exited), grace_s)
        except TimeoutError:
            log.warning("worker %s is in the middle of a long step: killing it", worker_id)
            child.kill()
    code = await exited
    log.info("worker %s exited with code %s", worker_id, code)
    rescued = 0
    if code != 0:
        async with engine.connect() as conn:
            # Being stopped is not the job's fault, so it does not cost it an attempt.
            if asked_to_stop:
                reason = "The worker was stopped"
            elif hung:
                reason = "The worker stopped responding"
            else:
                reason = exit_reason(code)
            rescued = await jobs.recover_from(
                conn, worker_id, reason, count_attempt=not asked_to_stop
            )
        if rescued:
            log.warning("job of worker %s recovered: %s", worker_id, reason)
    return WorkerExit(code, rescued)


async def supervise(
    engine: AsyncEngine,
    kinds: list[str],
    stop: asyncio.Event,
    health: Health,
    command: Sequence[str] = WORKER_COMMAND,
) -> None:
    loop = asyncio.get_running_loop()
    next_stuck_check = 0.0
    while not stop.is_set():
        pause = POLL_INTERVAL_S
        try:
            async with engine.connect() as conn:
                if loop.time() >= next_stuck_check:
                    await jobs.requeue_stuck(conn, LEASE_TIMEOUT_S)
                    await jobs.purge_done(conn)
                    next_stuck_check = loop.time() + STUCK_CHECK_S
                work = await jobs.waiting(conn, kinds)
            if work:
                result = await run_worker(engine, stop, command)
                if result.code == 0 or result.rescued or stop.is_set():
                    health.crashes = 0
                    pause = 0.0 if result.code == 0 else RETRY_S
                else:
                    health.crashes += 1
                    pause = crash_pause(health.crashes)
        except (SQLAlchemyError, OSError) as exc:  # the database is restarting
            log.warning("database not reachable: %s", type(exc).__name__)
            pause = RETRY_S
        await _sleep(stop, pause)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    engine = make_engine(database_url())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    kinds = worker_kinds()
    log.info("watching for jobs: %s", ", ".join(kinds))
    health = Health()
    health.tick()
    ticking = asyncio.create_task(health.keep_ticking())
    threading.Thread(target=_watchdog, args=(health,), daemon=True).start()
    await supervise(engine, kinds, stop, health)
    ticking.cancel()
    await engine.dispose()
    log.info("supervisor stopped")


if __name__ == "__main__":
    asyncio.run(main())
