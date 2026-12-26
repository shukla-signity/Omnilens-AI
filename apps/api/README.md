# apps/api

FastAPI backend (ADR 0001), managed with uv (ADR 0003), served by Uvicorn (ADR 0008). Holds all application and AI logic.

Run from `apps/api`, with the database up (`docker compose up -d db` from the repo root):

```bash
uv sync                                                              # create .venv from uv.lock
uv run --env-file ../../.env pytest -v                               # tests
uv run --env-file ../../.env uvicorn omnilens_api.main:app --reload  # dev server on :8000
```

Tests create and migrate their own `<db>_test` database (see `tests/conftest.py`), use a fake embedder, and never load the real model or touch your development data.

Embedding model: on first start the API downloads bge-small (~65 MB) to `EMBEDDING_CACHE_DIR` (a Docker volume in Compose; `~/.cache/omnilens/fastembed` when run locally).

Database schema (Alembic, ADR 0018). The API container runs the first command on start; locally, run it yourself after `docker compose up -d db`:

```bash
uv run --env-file ../../.env alembic upgrade head      # apply all migrations
uv run --env-file ../../.env alembic current           # which revision is the DB at?
uv run --env-file ../../.env alembic downgrade -1      # undo the last migration
uv run --env-file ../../.env alembic revision -m "what changed"   # new empty migration
```

Or run the whole stack in Docker from the repo root: `docker compose up -d --build`.
