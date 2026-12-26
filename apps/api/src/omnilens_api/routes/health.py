from fastapi import APIRouter
from sqlalchemy import text

from omnilens_api.db import Conn

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Deliberately does not touch the database."""
    return {"status": "ok"}


@router.get("/hello")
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
