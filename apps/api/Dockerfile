# syntax=docker/dockerfile:1
# Multi-stage build: stage 1 installs dependencies with uv,
# stage 2 copies only the finished virtualenv into a clean image.

# ---------- Stage 1: builder base ----------
FROM python:3.12-slim AS builder-base

# Copy the uv binary from Astral's official image (pinned to our uv version).
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

# UV_COMPILE_BYTECODE: precompile .pyc files so the container starts faster.
# UV_LINK_MODE=copy: copy files into the venv (hard links don't work across cache mounts).
# UV_PYTHON_DOWNLOADS=0: use the image's Python 3.12, never download another.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Only what decides WHICH dependencies to install. Our code is copied later, in each stage, so
# editing a .py file does not invalidate the (very large) dependency layer.
COPY pyproject.toml uv.lock ./

# ---------- Stage 1a: API dependencies (slim) ----------
FROM builder-base AS builder-api
# Dependencies first, in their own layer: they change rarely, so code edits don't trigger
# a full reinstall. Then our code, installed as a regular (non-editable) package.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---------- Stage 1b: worker dependencies (Docling + CPU PyTorch, ADR 0022; Whisper, ADR 0024) ----
# `--group` installs an optional dependency group from pyproject.toml. The `whisper` group is
# small (CTranslate2 + PyAV, which bundles FFmpeg's libraries), so it adds no apt packages.
FROM builder-base AS builder-worker
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --group docling --group whisper --no-install-project
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --group docling --group whisper --no-editable

# ---------- Stage 2: runtime base (what the API and the worker share) ----------
FROM python:3.12-slim AS runtime-base

# Run as an unprivileged user, not root.
RUN useradd --create-home --uid 10001 app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# Directories for data that must outlive the container. Creating them here, owned by
# `app`, matters: Docker copies this ownership into a new named volume on first use,
# so the non-root user can write to /models and /uploads.
RUN mkdir /models /uploads && chown app:app /models /uploads
ENV EMBEDDING_CACHE_DIR=/models \
    UPLOADS_DIR=/uploads

USER app
WORKDIR /app

# Alembic needs its config and migration scripts at runtime. They live outside src/,
# so they are not part of the installed package and must be copied separately.
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations

# ---------- Target `worker`: runs background jobs, no HTTP port ----------
FROM runtime-base AS worker
# Fonts: many PDFs reference standard fonts (Helvetica, Times) without embedding them. Docling
# renders each page to an image for its layout model; with no fonts installed the text is drawn
# wrongly and the model silently misses things (a heading vanished in our test). Liberation
# fonts are metric-compatible with Helvetica/Times/Courier.
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
USER app
# The venv must keep the same path it was built at (/app/.venv).
COPY --from=builder-worker --chown=app:app /app/.venv /app/.venv
# Docling downloads its layout and table models from Hugging Face on first use. Keep them
# in the `models` volume so a rebuilt container does not download ~400 MB again.
ENV HF_HOME=/models/hf
# The supervisor is small and stays running; it starts omnilens_api.worker when there is work.
CMD ["python", "-m", "omnilens_api.supervisor"]

# ---------- Target `api` (last stage = the default for a plain `docker build`) ----------
FROM runtime-base AS api
COPY --from=builder-api --chown=app:app /app/.venv /app/.venv
EXPOSE 8000

# 0.0.0.0: listen on all interfaces inside the container, so Docker's
# port mapping can reach it (127.0.0.1 would only accept in-container calls).
# Migrate, then start the server. `exec` replaces the shell with Uvicorn so it becomes
# PID 1 and receives SIGTERM from `docker compose stop` (a plain `&&` chain would not).
# If the migration fails, `&&` stops here: the container exits instead of serving
# an API whose tables don't match its code.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn omnilens_api.main:app --host 0.0.0.0 --port 8000"]
