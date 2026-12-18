# Phase 0: Foundations

## What we built
A containerized monorepo where `docker compose up` starts three services: Postgres 18 + pgvector, a FastAPI API and a React web app behind nginx. The web page calls the API, which reads from Postgres. Pre-commit hooks and a GitHub Actions workflow check every change. Merged in PR #2 (`phase-0/foundations` → `develop`), with a CI fix in a follow-up PR.

## Concepts (in my own words)
- **Container image vs container:** an image is a frozen filesystem plus a start command; a container is a running instance of it. Images are built in layers, and Docker reuses a layer when nothing it depends on changed.
- **Multi-stage Dockerfile:** one stage has the build tools (uv, Node) and produces an artifact (`.venv`, `dist/`); the final stage copies only that artifact into a clean base image. The result: smaller images with no build tools to attack (API 204 MB, web 68.6 MB).
- **Layer ordering for caching:** copy the lockfile and install dependencies *before* copying source code. Then a code change only rebuilds the last layers. Measured once: after a source edit, the dependency install was `CACHED` and the project install took 1.1 s. This matters more in later phases, when AI packages take minutes to install.
- **Docker Compose networking:** services in one Compose project share a private network where the service name is the hostname. The API reaches the database at `db:5432`; my laptop reaches it at `localhost:5434` through a published port.
- **Published ports and `127.0.0.1`:** `127.0.0.1:5434:5432` publishes the port only on my laptop's loopback interface. A bare `5434:5432` would also expose it to the local network. Inside a container, a server must listen on `0.0.0.0`, because `127.0.0.1` there means "this container only".
- **Named volumes:** the database files live in a Docker-managed volume (`omnilens_pgdata`), not in the container, so removing the container keeps the data. Only `docker compose down -v` deletes it. Postgres 18 images keep data under `/var/lib/postgresql/18/...`, so the volume is mounted at `/var/lib/postgresql`.
- **Healthchecks and `depends_on: service_healthy`:** "container started" doesn't mean "ready". `pg_isready` and an HTTP call to `/health` report readiness, and Compose starts api only after db is healthy, and web only after api is healthy.
- **Liveness vs readiness:** `/health` never touches the database. It only says "the process is alive", so a slow database doesn't make Docker restart a healthy API.
- **ASGI and the server/app split:** FastAPI is an application object; Uvicorn is the server that owns the port, parses HTTP, runs the event loop and calls `app(scope, receive, send)`. `TestClient` skips the network and calls the app directly.
- **Async + connection pool:** the API never blocks the event loop while waiting on I/O, so one process serves many slow requests (soon: LLM calls of 1–5 s). The SQLAlchemy engine keeps a pool of open connections that requests borrow and return.
- **Same-origin policy and the `/api` reverse proxy:** browsers block a page from reading responses from another origin unless CORS allows it. We avoid CORS by serving the app and proxying `/api/*` from one origin: Vite's proxy in development, nginx in Compose. nginx's `proxy_pass http://api:8000/` with a trailing slash strips the `/api/` prefix.
- **Lockfiles:** `uv.lock` and `package-lock.json` pin every direct and indirect dependency. `uv sync --frozen` and `npm ci` install exactly that and fail if the lockfile is out of date.
- **Git hooks and pre-commit:** git runs `.git/hooks/pre-commit` before creating a commit; a failing hook stops the commit. Hooks can be skipped with `--no-verify`, so CI is the real gate.
- **CI with GitHub Actions:** a workflow file defines triggers (PR, push, manual) and jobs. Each job runs on a fresh virtual machine, in parallel. A *service container* gives a job a throwaway Postgres. `permissions: contents: read` limits what the workflow's token can do.

## How the pieces fit
One request, from the browser to the database and back:

```mermaid
sequenceDiagram
  participant B as Browser
  participant N as web (nginx :8080)
  participant U as api (Uvicorn :8000)
  participant F as FastAPI app
  participant P as db (Postgres + pgvector)
  B->>N: GET /
  N-->>B: index.html + /assets/*.js (React app)
  B->>N: GET /api/hello (same origin)
  N->>U: GET /hello (prefix stripped, Compose DNS "api")
  U->>F: ASGI call (scope, receive, send)
  F->>P: SELECT server_version, pgvector version (pooled connection)
  P-->>F: 18.7, 0.8.7
  F-->>U: JSON
  U-->>N: HTTP 200
  N-->>B: HTTP 200, React renders it
```

Startup order: `db` (healthy via `pg_isready`) → `api` (healthy via `/health`) → `web` (healthy via `wget /`).

Quality gates, from earliest to latest: editor → pre-commit hooks on `git commit` → CI on the PR → (planned) branch protection, which blocks merging while CI is red.

## Decisions made this phase
- ADR 0001: FastAPI over Litestar and Django Ninja: the AI ecosystem's examples use it; async and streaming built in.
- ADR 0002: Vite + React + TS over Next.js: the web app is a thin client, so no second server layer.
- ADR 0003: uv over Poetry: one fast tool for Python version, venv, dependencies and lockfile.
- ADR 0004: GitHub Actions: native to where the code and PRs live.
- ADR 0005: `pgvector/pgvector:0.8.7-pg18`: plain Postgres plus pgvector, both versions pinned.
- ADR 0006: SQLAlchemy 2.0 async + psycopg 3: pooling now, `Vector` type and migrations in P1.
- ADR 0007: pytest + TestClient on httpx2 (Starlette deprecated httpx for its test client).
- ADR 0008: Uvicorn: server speed doesn't matter when LLM calls take seconds.
- ADR 0009: same-origin `/api` proxy (Vite dev proxy + nginx) over CORS.
- ADR 0010: npm over pnpm: one small frontend.
- ADR 0011: Ruff over flake8 + Black + isort.
- ADR 0012: oxlint, kept from the Vite template.
- ADR 0013: pre-commit, including private-key detection.

## Gotchas and bugs we hit
- **Port 5432 already in use** by a Postgres installed directly on the laptop. Published ours on 5434 instead.
- **nvm and non-interactive shells:** `node`/`npm` were "not found" because nvm only adds Node to `PATH` in shells that load `~/.bashrc`. Git hooks have the same problem, so the oxlint hook uses pre-commit's own Node environment (`language: node`) with a pinned oxlint version.
- **Hanging page when the API is down:** Docker still resolved `api`, but nothing answered, and nginx waited its default 60 s. `proxy_connect_timeout 5s` made it fail in about 3 s.
- **Template file without a final newline:** `end-of-file-fixer` fixed `favicon.svg` on the first run. Auto-fixing hooks fail on purpose so you review the change.
- **CI failed on GitHub but the PR merged anyway:** `astral-sh/setup-uv@v10` doesn't exist. That action publishes only full version tags (`v10.4.2`), unlike `actions/checkout@v7`. The jobs that used it died in "Set up job"; the others passed. Fixed by pinning `v10.4.2`. Two lessons: verify that every `uses:` ref resolves (`git ls-remote --tags`), and turn on branch protection so a red PR can't be merged.

## Measured results
P0 has no resume metrics yet. These facts were each measured once, by hand, on this laptop:

| Metric | Value | How measured |
|---|---|---|
| API image size | 204 MB | `docker images` |
| Web image size | 68.6 MB | `docker images` |
| Rebuild after a source edit | dependency layer `CACHED`; project install 1.1 s | `docker compose build --progress=plain` |
| Time to error when the API is down | ~60 s → ~3 s | `curl -w %{time_total}` before/after `proxy_connect_timeout 5s` |

## Interview questions
1. **Q: Why a multi-stage Docker build, and how do you keep rebuilds fast?**
   A: The build stage holds tools such as uv or Node and produces an artifact; the runtime stage copies only that artifact into a clean base image, so the image is smaller and has less attack surface. For speed, copy the lockfile and install dependencies before copying source code, so code changes reuse the cached dependency layer. A BuildKit cache mount keeps the package cache between builds without baking it into the image.

2. **Q: Your API container starts before Postgres is ready and crashes. How do you fix it?**
   A: Add a healthcheck to the database (`pg_isready`) and make the API depend on it with `depends_on: condition: service_healthy`. A plain `depends_on` only waits for the container to *start*, not for the database to accept connections. In the app, `pool_pre_ping` also recovers from database restarts.

3. **Q: What is the difference between FastAPI and Uvicorn?**
   A: FastAPI is the ASGI application: routing, validation, dependency injection. Uvicorn is the ASGI server: it listens on the port, parses HTTP, runs the event loop and calls the app via `app(scope, receive, send)`. They're separable, so any ASGI server can run any ASGI app, and tests can call the app in-process without a server.

4. **Q: How does your frontend call the API without CORS?**
   A: Both are served from one origin. nginx serves the built React app and reverse-proxies `/api/*` to the API service, stripping the prefix (the trailing slash on `proxy_pass` does that). In development, Vite's dev server proxy does the same. Because the browser only sees one origin, the same-origin policy never blocks the calls.

5. **Q: Why have both pre-commit hooks and CI?**
   A: Hooks give fast feedback on the developer's machine before a commit exists, but they can be skipped (`--no-verify`) or not installed. CI runs the same checks plus integration tests on a clean machine for every PR, and with branch protection it blocks merging. In this project, CI also caught a problem no local hook could: a broken action reference in the workflow itself.

## Resume bullet
Built a containerized monorepo (FastAPI, React/TypeScript, Postgres + pgvector) with Docker Compose health-gated startup, nginx reverse proxy, pre-commit hooks and a GitHub Actions pipeline running lint, integration tests and a full-stack smoke test on every PR.
