# 0014: Embeddings: fastembed + bge-small-en-v1.5

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
P1 must turn every chunk and every question into a vector so pgvector can find the chunks closest in meaning. The embedding step runs once per chunk at upload and once per question, so rate limits, privacy and Docker image size all matter.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| fastembed + `BAAI/bge-small-en-v1.5` | Local ONNX runtime, 384-dim vectors, CPU only | No rate limits or API key; documents never leave the laptop; no PyTorch (small image); deterministic | Smaller model, lower quality than large API models; English-focused; first run downloads ~130 MB | Good: CPU is enough | High: local embeddings, ONNX |
| Gemini embedding API | `gemini-embedding-001`, 3072-dim (reducible to 768) | Higher quality; nothing to run locally | API key; shares free-tier daily limits (reported ~1k requests/day, unverified); every document is sent to Google | OK but limited | Medium |
| sentence-transformers | Same bge model via PyTorch | Most tutorials use it; needed for fine-tuning in P7 | Pulls PyTorch: image grows by 1 GB+, slow builds on a laptop | Heavy | High |

## Decision
We chose **fastembed with `BAAI/bge-small-en-v1.5`** (384 dimensions): free, private, unlimited and light. Chunks are embedded with `passage_embed`, questions with `query_embed` (bge expects a query instruction prefix).

## Consequences
- What gets easier: ingestion and eval runs cost nothing and never hit a quota; CI can use a fake embedder.
- What gets harder / what we give up: lower retrieval quality than larger models; the `vector(384)` column ties the schema to this model, so switching models means re-embedding everything.
- When we'd revisit this: if P1/P3 evals show embedding quality is the bottleneck (try a larger bge or an API model), or when P7 needs fine-tuning.

## What I learned
_To fill in, in your own words: why does the same model need different handling for queries and passages, and what breaks if you change the embedding model after data is stored?_
