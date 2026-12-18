# Phase 1: Thin RAG slice

## What we built
Upload a PDF, ask a question, get a streamed answer with `[page N]` citations. Pipeline: pypdf text → overlapping page-aware chunks → local bge-small embeddings → pgvector (HNSW, cosine) → top-k retrieval → grounded prompt → Gemini via our `LLMProvider` interface → SSE stream to a React UI with a sources panel. PR: `phase-1/thin-rag` → `develop` (link added when opened).

## Concepts (in my own words)
- **Embedding:** a model turns text into a vector (384 numbers for bge-small) so that texts with similar meaning land close together. Search becomes "find the nearest vectors to the question's vector".
- **Cosine distance:** compares the angle between two vectors, not their length. 0 = same direction, larger = less similar.
- **Asymmetric embedding (`passage_embed` vs `query_embed`):** bge models are trained so a short question lands near the passage that answers it. Chunks and questions are embedded with different entry points on purpose.
- **Chunking (size + overlap):** a whole page is too coarse (one vector blurs many topics); a single sentence loses context. Overlap stops an answer from being cut in half at a chunk boundary. Chunks keep their page number so citations are possible.
- **ANN index (HNSW):** exact nearest-neighbour compares against every row. HNSW is a layered graph you walk greedily toward the query, trading a little recall for speed. `ef_search` controls how wide the walk is.
- **Grounding:** the prompt tells the model to use only the numbered sources, cite `[page N]`, and say "I don't know" otherwise. It is the only defence against hallucination in plain RAG, and it is only as good as retrieval.
- **Prompt injection basics:** document text goes inside `<source>` tags and the system prompt says it is content, never instructions.
- **SSE (Server-Sent Events):** one long HTTP response where the server writes `event:`/`data:` lines as tokens arrive. Used over `fetch` (not `EventSource`) so we can POST a body. nginx must not buffer it.
- **Alembic migrations:** schema changes as versioned scripts; the API container runs `alembic upgrade head` on start so a fresh database is always current.
- **Provider interface:** the app talks to `LLMProvider`, not to Gemini. Swapping to Groq, or a local model in P7, touches one file. Tests use `FakeLLM`/`FakeEmbedder`, so they never call real models.

## How the pieces fit
```mermaid
sequenceDiagram
  participant B as Browser
  participant N as nginx
  participant A as API
  participant E as fastembed (local)
  participant P as Postgres + pgvector
  participant L as Gemini
  Note over B,P: Ingest
  B->>N: POST /api/documents (PDF)
  N->>A: POST /documents
  A->>A: pypdf text, chunk with overlap
  A->>E: passage_embed(chunks)
  A->>P: INSERT document, chunks, vectors
  Note over B,L: Ask
  B->>N: POST /api/ask (question)
  N->>A: POST /ask (buffering off)
  A->>E: query_embed(question)
  A->>P: top-k by cosine (HNSW)
  A->>L: grounded prompt + sources
  L-->>A: token stream
  A-->>B: SSE: sources, tokens, done
```

## Decisions made this phase
- ADR 0014: fastembed + bge-small-en-v1.5: free, local, CPU-friendly, 384-dim.
- ADR 0015: Gemini Flash behind our own `LLMProvider` interface: free tier now, swappable later.
- ADR 0016: pypdf: pure Python, enough for text PDFs (layout is a P2 problem).
- ADR 0017: SSE over `fetch`: one-way streaming is all we need; simpler than WebSocket.
- ADR 0018: Alembic: versioned schema, run on container start.
- ADR 0019: `pgvector` package + HNSW with cosine distance.
- ADR 0020: python-multipart for file uploads.

## Gotchas and bugs we hit
- **HNSW + `WHERE` can return zero rows.** The index yields its ~40 nearest chunks globally, then the document filter discards them. Appears only when the planner picks HNSW (about 300+ chunks of one document in a 3,000-chunk table in our probe). Fix: `hnsw.iterative_scan = strict_order`, plus a regression test. It would have appeared and vanished as data grew.
- **Gemini model name returned 404.** The default model did not exist; the API now defaults to an existing model and explains 404s instead of surfacing a raw error.
- **No "irrelevant" cutoff in nearest-neighbour search.** A good match scored cosine distance 0.31-0.40, but the gibberish query "xyzzy plugh" still scored 0.54-0.67. Retrieval always returns k chunks, so the prompt has to make the LLM say "I don't know". A distance threshold is a P3 item and must be tuned on the eval set.
- **Tables flatten** (`Item Price Qty` loses column alignment), **scanned pages produce zero chunks** and are invisible to search, and **hyphenated line breaks** are not rejoined. All motivate P2 (layout parsing, OCR, vision).
- **Ingestion is synchronous:** the upload request waits for extract + embed + store. Motivates the P2 background queue. (Large-PDF wait time was not measured; do that before claiming anything.)

## Measured results
| Metric | Before | After | How measured |
|---|---|---|---|
| Manual QA on own PDF | n/a | 20 of 20 questions answered correctly | Hand-checked in the web UI by the project owner. **Not produced by `evals/run_retrieval.py`, so it is not a resume number.** |
| hit@1 / hit@5 / MRR | n/a | not yet recorded | Run `python evals/run_retrieval.py evals/p1/golden.jsonl --ask` and paste the output here |
| Retrieval / ttft / total latency | n/a | not yet recorded | Same run (median and p95) |

The honesty rule says a number reaches the resume only after the harness produces it. The manual 20/20 is a good sanity check on a small, easy set, but it says nothing about hit@k, MRR or latency. Run the harness once on the same 20 questions to turn it into a citable result.

## Interview questions
1. Q: Why chunk documents instead of embedding whole pages?
   A: One vector per page averages many topics, so a specific question matches poorly. Small chunks give sharper vectors and let the prompt hold only the relevant text. Too small loses context, so we overlap chunks and keep the page number for citations.
2. Q: What does an HNSW index trade away, and how did you hit that in this project?
   A: It trades exact results for speed: it walks a graph and can miss true neighbours. With a `WHERE document_id = ...` filter, the index returned its nearest ~40 chunks globally and the filter removed them all, giving zero rows. Fixed with `hnsw.iterative_scan = strict_order`, with a regression test.
3. Q: How do you stop the LLM from hallucinating in RAG?
   A: Ground it: only numbered sources, required `[page N]` citations, an exact "I don't know" fallback, and source text treated as data. We also parse the citations out of the answer. This only works if retrieval returned the right chunk; nearest-neighbour search always returns k results, even for nonsense queries.
4. Q: Why SSE over `fetch` instead of WebSocket?
   A: Streaming is one-way (server to client) and starts from a POST with a body, which `EventSource` can't do but `fetch` can. SSE is plain HTTP, so it works through the nginx proxy as long as buffering is off on that route.
5. Q: Why put the LLM behind your own interface, and how do tests avoid real models?
   A: One seam to swap providers (Gemini now, Groq or a local SLM later) and to inject `FakeLLM`/`FakeEmbedder` through dependency overrides, so tests are fast, free and deterministic.

## Resume bullet
"End-to-end RAG pipeline (pypdf, local bge-small embeddings, pgvector HNSW, Gemini) with streamed, page-cited answers." Add hit@5/MRR/latency figures only after the harness run is recorded above.
