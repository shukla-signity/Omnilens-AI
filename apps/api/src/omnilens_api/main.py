"""FastAPI application factory."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from omnilens_api.config import (
    MAX_UPLOAD_BYTES,
    MAX_VIDEO_UPLOAD_BYTES,
    database_url,
    embedding_cache_dir,
    gemini_api_key,
    gemini_model,
    uploads_dir,
)
from omnilens_api.db import make_engine
from omnilens_api.embeddings import Embedder, FastEmbedEmbedder
from omnilens_api.llm.base import LLMProvider
from omnilens_api.llm.gemini import GeminiProvider
from omnilens_api.rerank import FastEmbedReranker, LazyReranker, Reranker
from omnilens_api.routes import ask, auth, conversations, documents, health, search


def create_app(
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    llm: LLMProvider | None = None,
    uploads: Path | None = None,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
    max_video_upload_bytes: int = MAX_VIDEO_UPLOAD_BYTES,
) -> FastAPI:
    """Build the app. Tests pass fake `embedder`, `reranker`, `llm` and a temp `uploads` dir."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Runs once at startup (before yield) and once at shutdown (after yield).
        app.state.engine = make_engine(database_url())
        # Loading the model takes seconds (and downloads it on the very first run),
        # so do it in a worker thread instead of blocking the event loop.
        app.state.embedder = embedder or await asyncio.to_thread(
            FastEmbedEmbedder.load, embedding_cache_dir()
        )
        # Not loaded here: only `mode=rerank` questions need it, so the first one loads it.
        app.state.reranker = reranker or LazyReranker(
            lambda: FastEmbedReranker.load(embedding_cache_dir())
        )
        # No key = no LLM: the app still starts (upload and search work) and /ask answers 503.
        key = gemini_api_key()
        app.state.llm = llm or (GeminiProvider(key, gemini_model()) if key else None)
        app.state.uploads_dir = uploads or uploads_dir()
        app.state.uploads_dir.mkdir(parents=True, exist_ok=True)
        app.state.max_upload_bytes = max_upload_bytes
        app.state.max_video_upload_bytes = max_video_upload_bytes
        yield
        await app.state.engine.dispose()  # close pooled connections cleanly

    app = FastAPI(title="OmniLens AI API", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(documents.router)
    app.include_router(search.router)
    app.include_router(ask.router)
    app.include_router(conversations.router)
    return app


app = create_app()  # what Uvicorn runs: omnilens_api.main:app
