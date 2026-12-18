# apps/api

FastAPI backend (ADR 0001), managed with uv (ADR 0003), served by Uvicorn (ADR 0008). Holds all application and AI logic.

Run from `apps/api`, with the database up (`docker compose up -d db` from the repo root):

```bash
uv sync                                                              # create .venv from uv.lock
uv run --env-file ../../.env pytest -v                               # tests
uv run --env-file ../../.env uvicorn omnilens_api.main:app --reload  # dev server on :8000
```

Or run the whole stack in Docker from the repo root: `docker compose up -d --build`.
