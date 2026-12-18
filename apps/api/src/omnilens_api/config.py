"""Settings read from environment variables (see .env.example at the repo root)."""

import os


def database_url() -> str:
    """SQLAlchemy URL. The `postgresql+psycopg` prefix selects the psycopg 3 driver."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and load it.")
    return url
