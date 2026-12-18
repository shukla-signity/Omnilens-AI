# 0019: Vector search: pgvector Python package + HNSW index

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
We need a `vector(384)` column type usable from SQLAlchemy, and nearest-neighbour search that stays fast as chunks grow.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| `pgvector` package + HNSW index (`vector_cosine_ops`) | `Vector` SQLAlchemy type; graph-based approximate nearest-neighbour index | Fast queries; works on an empty table; good recall; query-time `hnsw.ef_search` knob | Slower to build and more memory than IVFFlat; approximate results | Fine at this scale | High |
| IVFFlat index | Clusters vectors into lists | Faster to build, less memory | Needs data before building; recall depends on lists/probes | Fine | Medium |
| No index (exact scan) | Compare against every row | Perfect recall; simplest | Slows down linearly with chunk count | Fine until large | Low |

## Decision
We chose the **`pgvector` Python package with an HNSW index using cosine distance** (`<=>`), matching how bge models are trained. We will measure recall and latency in the evals rather than assume them.

## Consequences
- What gets easier: one SQL `ORDER BY embedding <=> :q LIMIT k` query; filtering by document in the same statement.
- What gets harder / what we give up: approximate search can miss a true neighbour; index build time and memory grow with data.
- When we'd revisit this: if measured recall drops or latency grows with corpus size (P3 and P4 evals).

## What I learned
_To fill in, in your own words: how does HNSW find neighbours without comparing every vector, and what do you trade for the speed?_
