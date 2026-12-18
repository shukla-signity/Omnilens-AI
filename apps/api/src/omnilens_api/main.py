"""FastAPI application factory."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from omnilens_api.config import (
    MAX_UPLOAD_BYTES,
    database_url,
    embedding_cache_dir,
    uploads_dir,
)
from omnilens_api.db import make_engine
from omnilens_api.embeddings import Embedder, FastEmbedEmbedder
from omnilens_api.routes import documents, health, search


def create_app(
    embedder: Embedder | None = None,
    uploads: Path | None = None,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
) -> FastAPI:
    """Build the app. Tests pass a fake `embedder` and a temp `uploads` directory."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Runs once at startup (before yield) and once at shutdown (after yield).
        app.state.engine = make_engine(database_url())
        # Loading the model takes seconds (and downloads it on the very first run),
        # so do it in a worker thread instead of blocking the event loop.
        app.state.embedder = embedder or await asyncio.to_thread(
            FastEmbedEmbedder.load, embedding_cache_dir()
        )
        app.state.uploads_dir = uploads or uploads_dir()
        app.state.uploads_dir.mkdir(parents=True, exist_ok=True)
        app.state.max_upload_bytes = max_upload_bytes
        yield
        await app.state.engine.dispose()  # close pooled connections cleanly

    app = FastAPI(title="OmniLens AI API", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(documents.router)
    app.include_router(search.router)
    return app


app = create_app()  # what Uvicorn runs: omnilens_api.main:app
