# syntax=docker/dockerfile:1
# Multi-stage build: stage 1 installs dependencies with uv,
# stage 2 copies only the finished virtualenv into a clean image.

# ---------- Stage 1: builder ----------
FROM python:3.12-slim AS builder

# Copy the uv binary from Astral's official image (pinned to our uv version).
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv

# UV_COMPILE_BYTECODE: precompile .pyc files so the container starts faster.
# UV_LINK_MODE=copy: copy files into the venv (hard links don't work across cache mounts).
# UV_PYTHON_DOWNLOADS=0: use the image's Python 3.12, never download another.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# 1) Dependencies only. These files change rarely, so this layer stays cached
#    and code edits don't trigger a full reinstall.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# 2) Our code, installed into the venv as a regular (non-editable) package.
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---------- Stage 2: runtime ----------
FROM python:3.12-slim AS runtime

# Run as an unprivileged user, not root.
RUN useradd --create-home --uid 10001 app

# The venv must keep the same path it was built at (/app/.venv).
COPY --from=builder --chown=app:app /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER app
WORKDIR /app
EXPOSE 8000

# 0.0.0.0: listen on all interfaces inside the container, so Docker's
# port mapping can reach it (127.0.0.1 would only accept in-container calls).
CMD ["uvicorn", "omnilens_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
