"""Settings read from environment variables (see .env.example at the repo root)."""

import os
from pathlib import Path


def database_url() -> str:
    """SQLAlchemy URL. The `postgresql+psycopg` prefix selects the psycopg 3 driver."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and load it.")
    return url


def embedding_cache_dir() -> Path:
    """Where fastembed stores the downloaded model (~70 MB).

    fastembed's own default is the system temp dir, which a reboot (or a fresh container)
    wipes, forcing a re-download. We always pick an explicit, persistent location.
    """
    return Path(os.environ.get("EMBEDDING_CACHE_DIR", "~/.cache/omnilens/fastembed")).expanduser()


def uploads_dir() -> Path:
    """Where original uploaded PDFs are kept, named by their sha256."""
    return Path(os.environ.get("UPLOADS_DIR", "~/.local/share/omnilens/uploads")).expanduser()


# Largest PDF we accept. nginx's client_max_body_size must be at least this.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
