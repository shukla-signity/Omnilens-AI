# 0018: Schema migrations: Alembic

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
P1 creates the first real tables (`documents`, `chunks`). The schema will keep changing in later phases (P2 to P6), and every change must be repeatable on a laptop, in CI and later in deployment.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Alembic | SQLAlchemy's migration tool; versioned Python scripts | Standard with SQLAlchemy (ADR 0006); upgrade and downgrade; reviewable in PRs | Another concept to learn; async setup needs care | Light | High |
| Plain SQL init files only | Files in `infra/db/init/` | Nothing new to learn | Run only on an empty volume; no history or ordering for changes | Light | Low |
| Hand-run SQL | Run statements manually | Zero setup | Not repeatable; drift between environments | Light | Low |

## Decision
We chose **Alembic**. The API container runs `alembic upgrade head` on start; the `vector` extension is created inside the first migration (the init SQL file stays as a harmless safety net).

## Consequences
- What gets easier: every environment reaches the same schema by running one command; schema changes are reviewed as code.
- What gets harder / what we give up: migration files to maintain; autogenerate can't see everything (e.g. vector indexes), so those are written by hand.
- When we'd revisit this: not expected.

## What I learned
_To fill in, in your own words: what is a migration, and why can't you just edit the init SQL file?_
