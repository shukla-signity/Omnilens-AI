# Progress

**Current phase:** P0 Foundations (in progress, branch `phase-0/foundations`)
**Last updated:** 2026-12-18

## Done
- [x] Project direction, learning approach and roadmap agreed (see `docs/superpowers/specs/2026-12-17-omnilens-learning-roadmap-design.md`)
- [x] `CLAUDE.md`, `ROADMAP.md`, `ARCHITECTURE.md`, ADR and learning templates written

## Next (P0)
- [x] Concept primer: monorepo, Docker Compose, CI
- [x] Decide: API framework → FastAPI (ADR 0001)
- [x] Decide: web framework → Vite + React + TS (ADR 0002)
- [x] Decide: Python tooling → uv (ADR 0003)
- [x] Decide: CI → GitHub Actions (ADR 0004)
- [x] `git init`, create the GitHub repo, first commit
- [x] Monorepo folders + `.gitignore` + `.env.example` + `.nvmrc`
- [x] Docker Compose: Postgres + pgvector with healthcheck (ADR 0005, host port 5434)
- [x] API "hello" that reads from Postgres (FastAPI + Uvicorn, multi-stage Dockerfile, ADRs 0006-0008)
- [x] Web "hello" that calls the API (Vite + React + TS, nginx `/api` proxy, ADRs 0009-0010). **P0 checkpoint met:** `docker compose up` → http://localhost:8080 shows data read from Postgres via the API
- [x] Pre-commit hooks: hygiene + secrets, Ruff, oxlint (ADRs 0011-0013)
- [x] CI workflow written (`.github/workflows/ci.yml`): pre-commit, api-tests, web, compose-smoke; each job rehearsed locally
- [ ] CI green on a real PR into `develop` (needs push + PR)
- [ ] Write `docs/learning/phase-0.md`

## Open questions
- None yet.

## Later (ideas, not in the current phase)
- **nginx DNS caching.** nginx resolves `api` once at startup; if the API container ever gets a new IP, nginx keeps the old one (502s until `docker compose restart web`). Not seen yet (recreating kept the same IP). Fix if it bites: `resolver 127.0.0.11` + a variable in `proxy_pass`.
- **P1: nginx and streaming.** nginx buffers proxied responses by default; streamed LLM tokens need `proxy_buffering off` and a reviewed `proxy_read_timeout` on the streaming route.
- **P3: cross-encoder reranker.** Pros/cons, candidates and the measurement plan are in `ROADMAP.md` → P3 → "Reranker design notes". The model gets chosen by ADR in P3, after the golden eval set exists.
