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
- [ ] Web "hello" that calls the API
- [ ] CI: lint + tests on PR; pre-commit hooks
- [ ] Write `docs/learning/phase-0.md`

## Open questions
- None yet.

## Later (ideas, not in the current phase)
- **P3: cross-encoder reranker.** Pros/cons, candidates and the measurement plan are in `ROADMAP.md` → P3 → "Reranker design notes". The model gets chosen by ADR in P3, after the golden eval set exists.
