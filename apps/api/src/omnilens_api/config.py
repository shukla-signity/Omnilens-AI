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


# Largest PDF we accept. nginx's client_max_body_size must be at least the LARGER of the two.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Largest video. Streamed to disk while it arrives, so this is not held in memory.
MAX_VIDEO_UPLOAD_BYTES = 200 * 1024 * 1024


def whisper_model() -> str:
    """faster-whisper model size: tiny, base, small, medium... (ADR 0024). Bigger = slower
    and more accurate; `small` is the laptop-CPU compromise. Change it in .env."""
    return os.environ.get("WHISPER_MODEL") or "small"


def worker_kinds() -> list[str]:
    """Which jobs this worker takes (ADR 0038). Compose runs one worker for PDFs and one for
    audio/video, so neither ever loads the other's models."""
    raw = os.environ.get("WORKER_KINDS") or "ingest_pdf,ingest_video"
    return [k.strip() for k in raw.split(",") if k.strip()]


def model_idle_seconds() -> float:
    """How long a worker keeps its models in RAM with nothing to do. Short = RAM comes back
    sooner; long = fewer slow starts."""
    return float(os.environ.get("MODEL_IDLE_SECONDS") or 300)


def pdf_batch_pages() -> int:
    """Pages parsed and saved at a time (ADR 0039). Smaller = less lost by a crash and less RAM;
    larger = less overhead."""
    return max(1, int(os.environ.get("PDF_BATCH_PAGES") or 20))


def signup_invite_code() -> str | None:
    """Sign up needs this code (ADR 0037). Unset = nobody can create an account."""
    return os.environ.get("SIGNUP_INVITE_CODE") or None


def cookie_secure() -> bool:
    """Send the login cookie over HTTPS only. Set COOKIE_SECURE=1 wherever the app is public;
    leave it off for plain http://localhost."""
    return os.environ.get("COOKIE_SECURE") == "1"


def gemini_api_key() -> str | None:
    """The key lives only in .env / the environment, never in code or git (ADR 0015)."""
    return os.environ.get("GEMINI_API_KEY") or None


def max_vlm_calls() -> int:
    """Most vision-model calls per document. The free tier has a small daily quota, so a
    100-figure PDF must not be able to eat all of it (ADR 0023)."""
    return int(os.environ.get("MAX_VLM_CALLS", "20"))


def gemini_model() -> str:
    # A stable model name that exists on this API version (checked with models.list()).
    # "gemini-flash-latest" (missing) and "gemini-2.5-flash" (retired for new users) gave 404.
    return os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"


def memory_window_turns() -> int:
    """How many recent question/answer pairs the LLM sees word for word (ADR 0032). Older
    turns survive only in the rolling summary. Bigger = more context and more tokens per turn."""
    return int(os.environ.get("MEMORY_WINDOW_TURNS", "4"))
