# OmniLens AI: Architecture

This is the **target** system after all phases. Components are added phase by phase, and each one is confirmed through an ADR, so names marked "candidate" can change. Update this file at the end of every phase.

```mermaid
flowchart TB
  User((User)) --> Web[Web app<br/>chat, PDF viewer, graph, trust drawer, mic]
  Web -- HTTP / SSE / WebSocket --> API[API service]
  API --> PG[(Postgres + pgvector<br/>docs, chunks, vectors, BM25)]
  API --> Q[[Postgres jobs table]]
  Q --> Worker[Ingestion worker<br/>parse, VLM, Whisper, embed, extract entities]
  Worker --> PG
  Worker --> Neo[(Neo4j<br/>knowledge graph)]
  API --> Neo
  API --> RR[Reranker<br/>cross-encoder, top-50 to top-k]
  API --> Agents[Agent orchestrator<br/>planner, SQL analyst, researcher, action]
  Agents --> PG
  Agents --> Neo
  Agents --> Web2[Web search API]
  Agents -- after human approval --> Hooks[Slack / GitHub / Email webhooks]
  API --> LLM[Cloud LLMs<br/>Gemini Flash / Groq]
  API --> SLM[Local fine-tuned SLM<br/>Fast/Eco mode]
  API --> Voice[Voice pipeline<br/>VAD, STT, TTS]
  API -. traces .-> LF[Langfuse<br/>tracing + scores]
  CI[GitHub Actions<br/>lint, tests, RAG evals] -.-> API
```

## Current state (after P2)

```mermaid
flowchart LR
  B((Browser)) -->|":8080"| W["web<br/>nginx + React + Tailwind<br/>PDF viewer, video player<br/>/api/ask: buffering off"]
  W -->|"/api stripped"| A["api<br/>FastAPI + Uvicorn<br/>Alembic on start"]
  A -->|"save file, INSERT job<br/>answer 202"| P[("db<br/>Postgres 18 + pgvector<br/>documents, chunks, jobs")]
  A -->|"query_embed"| E["fastembed<br/>bge-small, local"]
  A -->|"HNSW cosine"| P
  A -->|"LLMProvider"| G["Gemini (free tier)"]
  P -->|"PDF job waiting"| KP["worker-pdf<br/>small supervisor"]
  P -->|"audio/video job waiting"| KM["worker-media<br/>small supervisor"]
  KP -->|"starts; exits when idle"| D["worker process<br/>Docling (CPU torch) + embedder"]
  KM -->|"starts; exits when idle"| S["worker process<br/>faster-whisper + embedder"]
  D -->|"figures, scanned pages"| G
  D -->|"saved batches, then chunks"| P
  S -->|"transcript chunks"| P
  P --- V[("omnilens_pgdata")]
  A --- U[("uploads volume<br/>PDF and MP4 originals")]
  D --- U
  S --- U
  A --- M[("models volume")]
  D --- M
  S --- M
  GH[GitHub PR] --> CI["GitHub Actions<br/>pre-commit · api-tests · web · compose-smoke"]
```

Endpoints: `/health`, `/hello`, `POST /documents` (202, queued), `GET /documents`, `GET /documents/{id}` (poll status), `POST /documents/{id}/reprocess`, `GET /documents/{id}/file` (Range/206, feeds the PDF viewer and video player), `GET /documents/{id}/transcript`, `GET /search`, `POST /ask` (SSE). Tests use `FakeEmbedder` / `FakeLLM`; no real model is called in CI (the Docling and Whisper integration tests skip themselves where those packages are absent).

What P2 added to `chunks`: `kind` (`text`, `table`, `figure`, `scan`, `video`), `bbox` (page fraction box for the PDF highlight), `start_s`/`end_s` (30 s video windows), `segments` (jsonb, one `{s, e, t}` per sentence, so a citation jumps to the exact sentence, not the window start). A citation is `[page N]` for PDFs and `[mm:ss]` for video.

| Service | Image / build | Host port | Healthcheck | Starts after |
|---|---|---|---|---|
| `db` | `pgvector/pgvector:0.8.7-pg18` (ADR 0005) | 5434 | `pg_isready` | none |
| `api` | `apps/api/Dockerfile` (uv, python:3.12-slim) | 8000 | `GET /health` | db healthy |
| `worker-pdf` | same Dockerfile, `worker` target (adds Docling, CPU torch, faster-whisper) | none | can still connect to the DB | api healthy |
| `worker-media` | same image as `worker-pdf`, `WORKER_KINDS=ingest_video` | none | can still connect to the DB | api healthy |
| `web` | `apps/web/Dockerfile` (Node build, nginx 1.30) | 8080 | `GET /` | api healthy |

All ports are bound to `127.0.0.1`.

**Accounts (ADR 0037).** `users` and `sessions` tables; `documents` and `conversations` have a `user_id`. Every route except `/health`, `/hello` and `/auth/*` needs the session cookie, and every query filters by owner. New endpoints: `POST /auth/signup`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`. nginx rate-limits signup and login.

## Components and why each one exists

| Component | Phase | What it does | Why it exists |
|---|---|---|---|
| **Web app** | P0 | Chat UI, PDF viewer with highlight, graph explorer, trust drawer, mic button | The user-facing product. Showing citations and traces visually is what makes the AI trustworthy. |
| **API service** | P0 | Handles requests, retrieval, prompting, streaming | One place for business logic, auth and LLM calls. Keeps API keys off the browser. |
| **Postgres + pgvector** | P0/P1 | Stores documents, chunks, embeddings, keyword index, app data | One database for relational data *and* vectors is simpler than a separate vector DB at this scale. You already know Postgres. |
| **Postgres queue + worker** | P2 | Runs slow jobs (parsing, VLM, transcription, embedding) in the background. The queue is a Postgres `jobs` table claimed with `FOR UPDATE SKIP LOCKED` (ADR 0021), not Redis | Ingesting a 100-page PDF or a 1-hour video takes minutes. An HTTP request can't wait that long. |
| **Reranker (cross-encoder)** | P3 | Re-scores the top ~50 hybrid search results against the question and keeps the best few (model is a candidate, chosen by ADR in P3) | Vector search compares precomputed vectors and misses fine details. A cross-encoder reads the question and chunk together, so the chunks the LLM sees are more relevant. |
| **Neo4j** | P5 | Stores entities and relationships | Multi-hop questions ("who owns tools that depend on X?") are natural graph traversals and awkward as SQL joins over chunks. |
| **Agent orchestrator** | P6 | Plans multi-step goals and calls tools | Some goals need several steps, data queries and actions, which one prompt can't do reliably. |
| **Cloud LLMs** | P1 | Generation, VLM, judging | Strong models at zero cost on free tiers. |
| **Local SLM** | P7 | Fast, cheap structured tasks | Repetitive extraction/SQL calls don't need a big model. It shows the cost/latency trade-off. |
| **Voice pipeline** | P8 | Speech in and out, interruptible | A natural interface. It teaches streaming and latency budgets. |
| **Langfuse** | P4 | Traces every LLM call, cost, latency, eval scores | You can't improve or debug what you can't see. It powers the trust drawer. |
| **GitHub Actions** | P0/P4 | Lint, tests, eval gates on every PR | Catches regressions, including answer-quality regressions, before merge. |

## Local infrastructure (laptop)
Everything except the cloud LLM APIs runs in **Docker Compose**: web, api, worker, postgres, neo4j, langfuse (and its own db). Expect high RAM use once all services are on. Compose profiles (decided in a later phase) can start only what the current phase needs.

## Data flows
1. **Ingest:** upload → API stores the file → job queued → worker parses, describes figures, transcribes, chunks, embeds and extracts entities → Postgres + Neo4j.
2. **Ask:** question → hybrid retrieve (dense + BM25) → rerank → (+ graph context) → LLM → streamed answer with citations → trace to Langfuse.
3. **Research:** goal → planner → sub-agents use tools → human approves actions → report.
4. **Voice:** mic audio → VAD → STT → the Ask/Research flow → TTS → speaker, interruptible.
