# 0028: Reranker: ms-marco-MiniLM-L-6 cross-encoder via fastembed

- **Date:** 2026-12-21
- **Phase:** P3
- **Status:** Accepted

## Context
Hybrid search (ADR 0027) finds candidates, but its order comes from signals that score the question and each chunk separately. Only the top 5 chunks reach the LLM, so their order matters. A cross-encoder reads question and chunk together and can tell "answers it" from "mentions the topic".

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **A. `Xenova/ms-marco-MiniLM-L-6-v2` via fastembed** | 22M-param cross-encoder, 80 MB, ONNX | Fast on CPU, no new dependency (fastembed is in ADR 0014), no torch in the API image | English only; ~512-token input limit | Excellent | High |
| B. `BAAI/bge-reranker-base` via fastembed | ~278M params, 1 GB | Stronger ranking | Several times slower on CPU; big download | OK, latency must be measured | High |
| C. `jinaai/jina-reranker-v1-turbo-en` via fastembed | Small English reranker, 8K context | Long chunks not truncated | Less known | Good | Medium |
| D. Cohere / Jina hosted API | Rerank as a service | No local compute | Chunk text leaves the laptop; rate limits; new HTTP client | Trial key only | Medium |
| E. Gemini Flash listwise | LLM orders the candidates | No new model | Spends free-tier quota, slow, non-deterministic | Competes with `/ask` for quota | Medium |

## Decision
We chose **A**, behind our own `Reranker` protocol (`omnilens_api/rerank.py`), with `FakeReranker` for tests. Mode `rerank` takes the top 20 hybrid candidates (RRF), scores each `(question, chunk)` pair, and keeps the best k. Switching to B or C is a one-line model-name change plus a measurement.

## Consequences
- What gets easier: no new dependency or service; swapping models is cheap; tests never load a model.
- What gets harder / what we give up: one forward pass per candidate on every `rerank` request (latency not yet measured); long table and transcript chunks are truncated at ~512 tokens, so their tail is never scored; scores are not calibrated across questions, so they cannot be used as a global "relevant enough" cutoff without tuning on the eval set.
- When we'd revisit this: after the golden-set measurements, compare A with B and C on recall and p50/p95 latency; keep the default mode `dense` until a measured gain justifies changing it.

## What I learned
A bi-encoder compares two precomputed vectors, so it is cheap and scales to the whole corpus but cannot see how the question and chunk words interact. A cross-encoder sees both together, which is more accurate but must run per candidate, so it belongs in a second stage over a short list.
