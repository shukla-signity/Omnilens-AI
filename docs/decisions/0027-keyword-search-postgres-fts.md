# 0027: Keyword search: Postgres full-text search

- **Date:** 2026-12-21
- **Phase:** P3
- **Status:** Accepted

## Context
Dense retrieval (ADR 0019) matches meaning, so it can miss exact terms: IDs, part numbers, names. With the real model, even the gibberish query "xyzzy plugh" scored 0.54-0.67 cosine distance against real chunks, so the vector alone cannot say "no match". P3 adds a keyword (sparse) search to fuse with the dense one.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **Postgres full-text (`tsvector` + GIN, `ts_rank_cd`)** | Built-in text search: a stemmed token index inside the table we already have | No new service or image; one migration; filters and joins work in the same SQL | Ranking is not true BM25 (no document-length normalisation by default, no IDF) | Excellent | Medium-high |
| ParadeDB `pg_search` | Postgres extension with real BM25 | Real BM25 | Needs a different Postgres image, which breaks ADR 0005; heavier | Heavier | High |
| `rank_bm25` (Python) | In-memory BM25 library | True BM25, tiny | Index lives in process memory and must be rebuilt on every ingest; no SQL filtering | OK for small data only | Medium |

## Decision
We chose **Postgres full-text search**. A generated `tsv` column (`to_tsvector('english', content)`) with a GIN index. The query is built with `plainto_tsquery` and its `&` turned into `|`, so a natural-language question matches chunks containing *any* of its meaningful words (stop words are dropped), ranked by `ts_rank_cd`. Chunks with no matching word are not returned at all.

## Consequences
- What gets easier: no new infrastructure; `document_id` filtering is a plain `WHERE`; the ranking is only used as an ordering, so Reciprocal Rank Fusion (a pure function, no new dependency) can fuse it with the dense list.
- What gets harder / what we give up: ranking quality is below true BM25, and the `english` config stems words, so non-English documents are only matched on exact tokens.
- When we'd revisit this: if the P3 golden-set measurements show keyword search is the weak leg, try `pg_search` or `rank_bm25` and compare on the same set.

## What I learned
Sparse search is keyword matching with an inverted index (token -> chunks); dense search is nearest-neighbour in embedding space. They fail in opposite ways, which is why fusing their ranks helps.
