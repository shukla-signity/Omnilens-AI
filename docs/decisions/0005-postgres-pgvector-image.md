# 0005: Database image: pgvector/pgvector:0.8.7-pg18

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
P0 needs Postgres running in Docker Compose. From P1, the app stores text embeddings and must find the chunks closest in meaning to a question (nearest-neighbour search), so the database needs the pgvector extension.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| `pgvector/pgvector:0.8.7-pg18` | Official Postgres image with pgvector added, from the pgvector maintainers | Plain Postgres plus exactly one extension; versions pinned exactly | No keyword-search (BM25) extension, which P3 may want | ~150 MB, light | High |
| `postgres:18` + build pgvector ourselves | Compile the extension in our own Dockerfile | Shows how extensions are built | Extra build step and maintenance, nothing new about AI | Slower builds | Medium |
| ParadeDB | Postgres with pgvector and `pg_search` (BM25) | P3 hybrid search in the same database | Chooses hybrid search before P3 shows the need; more moving parts | Heavier | Medium–high, premature |

## Decision
We chose **`pgvector/pgvector:0.8.7-pg18`**: plain Postgres plus pgvector, with both versions pinned. Postgres 18 has a year of patch releases; 19 is only months old and extensions may lag on it.

## Consequences
- What gets easier: vectors and normal relational data live in one database we already know how to operate; SQL joins between chunks, documents and metadata.
- What gets harder / what we give up: no BM25 keyword search yet; at very large scale a dedicated vector database could be faster.
- When we'd revisit this: in P3 if hybrid search needs BM25 inside Postgres, or if measured vector-search latency becomes a bottleneck.

## What I learned
_To fill in, in your own words: why keep vectors in Postgres instead of a separate vector database at this stage?_
