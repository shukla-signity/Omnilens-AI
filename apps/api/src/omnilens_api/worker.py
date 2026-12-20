"""The background worker: `python -m omnilens_api.worker` (ADR 0021).

Same image as the API, different command. It polls the `jobs` table, runs one job at a time
and records the outcome. Several workers can run side by side (SKIP LOCKED keeps them apart).
"""

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from omnilens_api import jobs
from omnilens_api.config import (
    database_url,
    embedding_cache_dir,
    gemini_api_key,
    gemini_model,
    max_vlm_calls,
    uploads_dir,
    whisper_model,
)
from omnilens_api.db import make_engine
from omnilens_api.embeddings import Embedder, FastEmbedEmbedder
from omnilens_api.ingest.layout import DoclingParser, PdfParser, PypdfParser
from omnilens_api.ingest.pipeline import (
    PermanentIngestError,
    ingest_pdf,
    ingest_video,
    set_status,
)
from omnilens_api.ingest.transcribe import Transcriber, WhisperTranscriber
from omnilens_api.llm.base import LLMProvider
from omnilens_api.llm.gemini import GeminiProvider

log = logging.getLogger("omnilens.worker")

POLL_INTERVAL_S = 1.0
# A job claimed longer ago than this is assumed to belong to a dead worker and is handed to
# another one. So it MUST be longer than the slowest legitimate job: Whisper on a laptop CPU
# takes roughly as long as the video, so 3 hours covers a 2-hour recording with margin.
LEASE_TIMEOUT_S = 3 * 60 * 60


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


Handler = Callable[[Context, AsyncConnection, jobs.Job], Awaitable[None]]


async def handle_ingest_pdf(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    await ingest_pdf(
        conn,
        ctx.embedder,
        ctx.parser,
        ctx.uploads,
        job.payload["document_id"],
        ctx.llm,
        ctx.max_vlm_calls,
    )


async def handle_ingest_video(ctx: Context, conn: AsyncConnection, job: jobs.Job) -> None:
    if ctx.transcriber is None:
        raise PermanentIngestError(
            "This worker has no speech-to-text model (the `whisper` dependency group is missing)"
        )
    await ingest_video(conn, ctx.embedder, ctx.transcriber, ctx.uploads, job.payload["document_id"])


HANDLERS: dict[str, Handler] = {
    "ingest_pdf": handle_ingest_pdf,
    "ingest_video": handle_ingest_video,
}


async def run_once(ctx: Context) -> bool:
    """Claim and run at most one job. Returns True if a job was processed."""
    async with ctx.engine.connect() as conn:
        await jobs.requeue_stuck(conn, LEASE_TIMEOUT_S)
        job = await jobs.claim(conn, list(HANDLERS))
        if job is None:
            return False
        log.info("job %s (%s) attempt %s/%s", job.id, job.kind, job.attempts, job.max_attempts)
        try:
            await HANDLERS[job.kind](ctx, conn, job)
        except Exception as exc:  # a job must never take the worker down
            await conn.rollback()  # discard half-finished work from the failed transaction
            permanent = isinstance(exc, PermanentIngestError)
            if not permanent:
                log.exception("job %s failed", job.id)
            outcome = await jobs.fail(conn, job.id, str(exc) or type(exc).__name__, permanent)
            document_id = job.payload.get("document_id")
            if document_id is not None:
                # Retrying: show 'queued' again. Out of attempts: show the error to the user.
                await set_status(
                    conn,
                    document_id,
                    "failed" if outcome == "failed" else "queued",
                    str(exc) if outcome == "failed" else None,
                )
        else:
            await jobs.complete(conn, job.id)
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


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    engine = make_engine(database_url())
    log.info("loading embedding model")
    embedder = await asyncio.to_thread(FastEmbedEmbedder.load, embedding_cache_dir())
    # PDF_PARSER=docling (default in the worker image) or pypdf (the light P1 baseline).
    parser_name = os.environ.get("PDF_PARSER", "docling")
    log.info("loading PDF parser: %s", parser_name)
    parser = (
        await asyncio.to_thread(DoclingParser.load) if parser_name == "docling" else PypdfParser()
    )
    key = gemini_api_key()
    llm = GeminiProvider(key, gemini_model()) if key else None
    log.info("vision model: %s", gemini_model() if llm else "none (figures and scans skipped)")
    transcriber = await _load_transcriber()
    ctx = Context(engine, embedder, uploads_dir(), parser, llm, max_vlm_calls(), transcriber)

    # `docker compose stop` sends SIGTERM: finish the current job, then exit cleanly.
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    log.info("worker ready")
    while not stop.is_set():
        if not await run_once(ctx):
            try:  # sleep, but wake immediately on shutdown
                await asyncio.wait_for(stop.wait(), POLL_INTERVAL_S)
            except TimeoutError:
                pass
    await engine.dispose()
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
