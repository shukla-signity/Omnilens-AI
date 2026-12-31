"""The process that does the heavy work: `python -m omnilens_api.worker` (ADRs 0021, 0038).

The supervisor (supervisor.py) starts it when a job is waiting. It runs one job at a time,
loads the models with the first one, keeps them while jobs keep coming, and exits after
MODEL_IDLE_SECONDS without work. Exiting is how the RAM is given back: Linux takes back
everything a finished process had, including PyTorch itself, which can't be unloaded.
"""

import asyncio
import logging
import os
import resource
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.exc import DataError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from omnilens_api import jobs
from omnilens_api.config import (
    database_url,
    embedding_cache_dir,
    gemini_api_key,
    gemini_model,
    max_vlm_calls,
    model_idle_seconds,
    pdf_batch_pages,
    uploads_dir,
    whisper_model,
    worker_kinds,
)
from omnilens_api.db import make_engine
from omnilens_api.embeddings import Embedder, FastEmbedEmbedder
from omnilens_api.ingest.layout import DoclingParser, PdfParser, PypdfParser
from omnilens_api.ingest.pipeline import (
    IngestPaused,
    PermanentIngestError,
    ingest_pdf,
    ingest_video,
    set_status,
)
from omnilens_api.ingest.transcribe import Transcriber, WhisperTranscriber
from omnilens_api.llm.base import LLMProvider, RateLimited
from omnilens_api.llm.gemini import GeminiProvider

log = logging.getLogger("omnilens.worker")

POLL_INTERVAL_S = 1.0
# A running job renews its lease this often (jobs.heartbeat)...
HEARTBEAT_S = 30.0
# ...and is handed to another worker after this long without a renewal. It no longer has to be
# longer than the slowest job, only long enough to survive a few missed heartbeats.
LEASE_TIMEOUT_S = 120.0
# A rate-limited job waits 1, 2, 4... minutes, at most an hour, and is given up on after this
# many waits without any progress: more than a day, so a daily quota has reset by then.
RATE_LIMIT_PAUSE_S = 60.0
RATE_LIMIT_PAUSE_CAP_S = 3600.0
MAX_DEFERRALS = 30
WAITING_FOR_QUOTA = "Waiting for the AI service's free limit to reset. This retries by itself."


class LeaseLost(Exception):
    """Our job was given to another worker while we were working on it (e.g. after a sleep)."""


@dataclass
class Context:
    """Everything a handler needs besides the job itself."""

    engine: AsyncEngine
    embedder: Embedder
    uploads: Path
    parser: PdfParser = field(default_factory=PypdfParser)
    llm: LLMProvider | None = None  # vision model for figures and scans; None = skip them
    max_vlm_calls: int = 20
    transcriber: Transcriber | None = None  # speech-to-text for videos; None = videos fail
    kinds: list[str] = field(default_factory=lambda: list(HANDLERS))
    worker_id: str | None = None
    batch_pages: int = 20
    # Loads the models into this context. Runs AFTER a job is claimed, so a failed download is
    # recorded on that job (retry, then an error the user can see) instead of being a crash.
    prepare: Callable[["Context"], Awaitable[None]] | None = None
    stop: asyncio.Event = field(default_factory=asyncio.Event)  # set = shutting down


Handler = Callable[[Context, AsyncConnection, jobs.Job], Awaitable[None]]


def _between_batches(ctx: Context, job: jobs.Job):
    """What an ingest calls between two saved batches, each on its own connection."""

    async def should_pause() -> bool:
        """Let go if we are shutting down, or so another waiting job gets its turn."""
        if ctx.stop.is_set():
            return True
        async with ctx.engine.connect() as c:
            return await jobs.waiting(c, [job.kind])

    async def batch_saved() -> None:
        async with ctx.engine.connect() as c:
            await jobs.progressed(c, job.id, ctx.worker_id)

    return should_pause, batch_saved


async def handle_ingest_pdf(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    should_pause, batch_saved = _between_batches(ctx, job)
    await ingest_pdf(
        conn,
        ctx.embedder,
        ctx.parser,
        ctx.uploads,
        job.payload["document_id"],
        ctx.llm,
        ctx.max_vlm_calls,
        ctx.batch_pages,
        should_pause,
        batch_saved,
    )


async def handle_ingest_video(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    if ctx.transcriber is None:
        raise PermanentIngestError(
            "This worker has no speech-to-text model (the `whisper` dependency group is missing)"
        )
    should_pause, batch_saved = _between_batches(ctx, job)
    await ingest_video(
        conn,
        ctx.embedder,
        ctx.transcriber,
        ctx.uploads,
        job.payload["document_id"],
        should_pause,
        batch_saved,
    )


HANDLERS: dict[str, Handler] = {
    "ingest_pdf": handle_ingest_pdf,
    "ingest_video": handle_ingest_video,
}


async def _keep_lease(ctx: Context, job: jobs.Job) -> None:
    """Renew the lease until cancelled. Returns only if the job is no longer ours."""
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        try:
            async with ctx.engine.connect() as conn:
                if not await jobs.heartbeat(conn, job.id, ctx.worker_id):
                    return
        except Exception:  # the database may be restarting: try again at the next beat
            log.warning("heartbeat for job %s failed", job.id, exc_info=True)


async def _run_job(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    if ctx.prepare is not None:
        await ctx.prepare(ctx)
    handler = HANDLERS.get(job.kind)
    if handler is None:
        raise PermanentIngestError(f"Unknown kind of job: {job.kind}")
    await handler(ctx, conn, job)


def _user_message(exc: Exception) -> str:
    """What the document shows. Our own ingest errors are written for the user; anything else
    can carry SQL, file paths or document text, so it stays in the log and the jobs table."""
    if isinstance(exc, PermanentIngestError):
        return str(exc)
    return f"Processing failed ({type(exc).__name__}). The details are in the worker log."


async def _wait_for_quota(
    ctx: Context, conn: AsyncConnection, job: jobs.Job, exc: RateLimited
) -> None:
    waits = job.payload.get("deferrals", 0)
    document_id = job.payload.get("document_id")
    if waits >= MAX_DEFERRALS:
        message = "The AI service's free limit did not reset for over a day. Try again later."
        await jobs.fail(conn, job.id, message, permanent=True, worker_id=ctx.worker_id)
        await set_status(conn, document_id, "failed", message)
        return
    backoff = min(RATE_LIMIT_PAUSE_S * 2**waits, RATE_LIMIT_PAUSE_CAP_S)
    delay = max(exc.retry_after or 0, backoff)
    log.warning("job %s is rate limited: trying again in %.0f s", job.id, delay)
    await set_status(conn, document_id, "queued", WAITING_FOR_QUOTA)
    await jobs.defer(conn, job.id, ctx.worker_id, delay, str(exc) or "rate limited")


async def _with_lease(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    """Run the job and its heartbeat side by side; whichever ends first decides."""
    work = asyncio.create_task(_run_job(ctx, conn, job))
    beat = asyncio.create_task(_keep_lease(ctx, job))
    try:
        await asyncio.wait({work, beat}, return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            raise LeaseLost(f"job {job.id} was given to another worker")
        work.result()  # raises whatever the job raised
    finally:
        work.cancel()
        beat.cancel()
        await asyncio.gather(work, beat, return_exceptions=True)


async def run_once(ctx: Context) -> bool:
    """Claim and run at most one job. Returns True if a job was processed."""
    async with ctx.engine.connect() as conn:
        await jobs.requeue_stuck(conn, LEASE_TIMEOUT_S)
        job = await jobs.claim(conn, ctx.kinds, ctx.worker_id)
        if job is None:
            return False
        log.info("job %s (%s) attempt %s/%s", job.id, job.kind, job.attempts, job.max_attempts)
        document_id = job.payload.get("document_id")
        try:
            await _with_lease(ctx, conn, job)
        except LeaseLost:
            raise  # not our job any more: touch nothing, and let main() end this process
        except IngestPaused:
            await conn.rollback()
            log.info("job %s paused, back in the queue", job.id)
            await set_status(conn, document_id, "queued")
            await jobs.release(conn, job.id, ctx.worker_id)
        except RateLimited as exc:
            await conn.rollback()
            await _wait_for_quota(ctx, conn, job, exc)
        except Exception as exc:  # a job must never take the worker down
            await conn.rollback()  # discard half-finished work from the failed transaction
            # DataError: Postgres refused the content itself, so a retry would parse it
            # all again only to be refused again.
            permanent = isinstance(exc, PermanentIngestError | DataError)
            if not permanent:
                log.exception("job %s failed", job.id)
            outcome = await jobs.fail(
                conn, job.id, str(exc) or type(exc).__name__, permanent, ctx.worker_id
            )
            if document_id is not None and outcome != "unknown":
                # Retrying: show 'queued' again. Out of attempts: show the error to the user.
                await set_status(
                    conn,
                    document_id,
                    "failed" if outcome == "failed" else "queued",
                    _user_message(exc) if outcome == "failed" else None,
                )
        else:
            await jobs.complete(conn, job.id, ctx.worker_id)
        # Linux reports this in KB. It is the highest since the process started, not per job.
        peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        log.info("job %s over; peak RAM of this process so far: %s MB", job.id, peak_mb)
        return True


async def _load_transcriber() -> Transcriber | None:
    size = whisper_model()
    log.info("loading speech-to-text model: faster-whisper %s", size)
    try:
        # Downloads ~480 MB into the `models` volume on the very first run.
        return await asyncio.to_thread(WhisperTranscriber.load, size, embedding_cache_dir())
    except ImportError:
        log.warning("faster-whisper is not installed: video uploads will fail")
        return None


async def load_models(ctx: Context) -> None:
    """Load what this worker's kinds need, once. Assigned last, so a failure half way leaves
    `prepare` in place and the next job tries again."""
    start = time.perf_counter()
    embedder = await asyncio.to_thread(FastEmbedEmbedder.load, embedding_cache_dir())
    if "ingest_pdf" in ctx.kinds:
        # PDF_PARSER=docling (default in the worker image) or pypdf (the light P1 baseline).
        name = os.environ.get("PDF_PARSER", "docling")
        log.info("loading PDF parser: %s", name)
        if name == "docling":
            ctx.parser = await asyncio.to_thread(DoclingParser.load)
    if "ingest_video" in ctx.kinds:
        ctx.transcriber = await _load_transcriber()
    ctx.embedder = embedder
    ctx.prepare = None
    log.info("models loaded in %.1f s", time.perf_counter() - start)


async def work_until_idle(ctx: Context, idle_s: float) -> None:
    """Run jobs until none has come for `idle_s` seconds, or we are told to stop."""
    last_job = time.monotonic()
    while not ctx.stop.is_set():
        if await run_once(ctx):
            last_job = time.monotonic()
        elif time.monotonic() - last_job >= idle_s:
            log.info("no work for %.0f s: exiting to free the models' RAM", idle_s)
            return
        else:
            try:  # sleep, but wake immediately on shutdown
                await asyncio.wait_for(ctx.stop.wait(), POLL_INTERVAL_S)
            except TimeoutError:
                pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    engine = make_engine(database_url())
    key = gemini_api_key()
    llm = GeminiProvider(key, gemini_model()) if key else None
    log.info("vision model: %s", gemini_model() if llm else "none (figures and scans skipped)")
    ctx = Context(
        engine,
        None,  # type: ignore[arg-type]  # load_models fills it in before any handler runs
        uploads_dir(),
        llm=llm,
        max_vlm_calls=max_vlm_calls(),
        kinds=worker_kinds(),
        worker_id=os.environ.get("WORKER_ID") or uuid.uuid4().hex,
        batch_pages=pdf_batch_pages(),
        prepare=load_models,
    )
    # SIGTERM: finish the current job (or the current batch of pages), then exit.
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, ctx.stop.set)
    try:
        await work_until_idle(ctx, model_idle_seconds())
    except LeaseLost as exc:
        # The model is still busy in a thread that can't be interrupted, and a normal exit would
        # wait for it. Nothing here is worth saving, so leave at once.
        log.warning("%s: exiting", exc)
        os._exit(1)
    await engine.dispose()
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
