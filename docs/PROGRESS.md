# Progress

**Current phase:** P0 Foundations (not started)
**Last updated:** 2026-12-17

## Done
- [x] Project direction, learning approach and roadmap agreed (see `docs/superpowers/specs/2026-12-17-omnilens-learning-roadmap-design.md`)
- [x] `CLAUDE.md`, `ROADMAP.md`, `ARCHITECTURE.md`, ADR and learning templates written

## Next (P0)
- [ ] Concept primer: monorepo, Docker Compose, CI
- [ ] Decide: API framework (ADR 0001)
- [ ] Decide: web framework
- [ ] Decide: Python tooling / package manager
- [ ] `git init`, create the GitHub repo, first commit
- [ ] Monorepo folders + `.gitignore` + `.env.example`
- [ ] Docker Compose: Postgres + pgvector with healthcheck
- [ ] API "hello" that reads from Postgres
- [ ] Web "hello" that calls the API
- [ ] CI: lint + tests on PR; pre-commit hooks
- [ ] Write `docs/learning/phase-0.md`

## Open questions
- None yet.

## Later (ideas, not in the current phase)
- **P3: cross-encoder reranker.** Pros/cons, candidates and the measurement plan are in `ROADMAP.md` → P3 → "Reranker design notes". The model gets chosen by ADR in P3, after the golden eval set exists.
