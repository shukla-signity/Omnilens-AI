# 0006: Database access: SQLAlchemy 2.0 (async) + psycopg 3

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
The API must run SQL without blocking the event loop (FastAPI is async). From P1 it must also read and write pgvector `vector` columns and evolve the schema.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| SQLAlchemy 2.0 (async) + psycopg 3 | Standard Python SQL toolkit (Core + optional ORM) on the modern Postgres driver | pgvector's Python package ships a `Vector` type for it; pairs with Alembic for migrations; raw SQL still available | More to learn than a bare driver | Light | High |
| psycopg 3 alone | The driver only, async, hand-written SQL | Nothing hides the SQL | Hand-written row mapping and migrations | Light | Medium |
| asyncpg alone | Fastest async Postgres driver | Raw speed | Manual vector codecs; no ORM/migrations | Light | Medium |

## Decision
We chose **SQLAlchemy 2.0 (async) with the psycopg 3 driver**. P0 uses only `text()` SQL so nothing is hidden; the ORM, `Vector` type and Alembic are available when P1 needs them.

## Consequences
- What gets easier: connection pooling, vector columns in P1, migrations later.
- What gets harder / what we give up: an abstraction layer to learn; slightly slower than raw asyncpg.
- When we'd revisit this: if measured DB-call overhead became a real latency bottleneck.

## What I learned
_To fill in, in your own words: what does a connection pool do, and why must DB calls be async in a FastAPI app?_
