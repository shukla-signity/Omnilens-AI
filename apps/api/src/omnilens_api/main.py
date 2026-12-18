"""FastAPI application: P0 'hello' endpoints."""

from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.config import database_url
from omnilens_api.db import get_conn, make_engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once at startup (before yield) and once at shutdown (after yield).
    app.state.engine = make_engine(database_url())
    yield
    await app.state.engine.dispose()  # close pooled connections cleanly


app = FastAPI(title="OmniLens AI API", lifespan=lifespan)

Conn = Annotated[AsyncConnection, Depends(get_conn)]


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Deliberately does not touch the database."""
    return {"status": "ok"}


@app.get("/hello")
async def hello(conn: Conn) -> dict[str, str]:
    """Reads from Postgres: server version and the installed pgvector version."""
    row = (
        await conn.execute(
            text(
                "SELECT current_setting('server_version') AS postgres, "
                "(SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector"
            )
        )
    ).one()
    return {
        "message": "Hello from OmniLens AI",
        "postgres": row.postgres,
        "pgvector": row.pgvector or "not installed",
    }
