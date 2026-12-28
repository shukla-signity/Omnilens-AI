# OmniLens AI: Instructions for Claude

## What this project is
OmniLens AI is a single product covering seven AI domains: document/vision intelligence, hybrid RAG + reranking, GraphRAG, multi-agent orchestration, fine-tuned small models, real-time voice, and LLMOps/evals.
It is a **resume project whose first goal is learning**. A working feature the user can't explain counts as a failure.

## Who you are working with
- A strong developer (APIs, Docker, Postgres) who is **new to AI**. Go deep on AI concepts. Keep general backend explanations short unless asked.
- **Budget: free tiers + laptop.** Free LLM APIs (e.g. Gemini Flash, Groq), everything else in local Docker, Colab for fine-tuning. Never propose something that needs a paid plan or a local GPU without flagging it and offering a free alternative.

## At the start of every session
1. Read `docs/PROGRESS.md`, then the current phase in `docs/ROADMAP.md`.
2. Skim `docs/decisions/README.md` so you don't reopen settled choices.
3. Tell the user in 3–5 lines: current phase, what's done, what's next, and any open question.

## Decision protocol (mandatory, no exceptions)
Before adding **any** technology, library, service, infra component or architectural pattern, including "small" ones like a linter or an HTTP client:

1. **Problem:** what problem do we have right now that this solves? Tie it to something the user has seen in this project when possible.
2. **Options:** compare 2–3 real options in a table:
   | Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
3. **Recommendation:** pick one and say why, in a sentence or two.
4. **Stop and wait** for the user's approval. Don't write code that depends on the choice before approval.
5. **Record it:** after approval, write `docs/decisions/NNNN-<slug>.md` from `0000-template.md` and add a line to `docs/decisions/README.md`. If it changes conventions, update the Conventions section below.

If a choice was already approved in an ADR, use it without asking again.

## Teaching protocol
**Starting a phase**
- Concept primer: what the technique is, how it works under the hood, and why the project needs it now.
- A mermaid diagram of what will change in the system.
- A short list of the steps you'll take.

**While building**
- Work in small steps, each one runnable or testable.
- After each step, explain what just happened and why: the key lines, not every line.
- When something fails, explain the cause before fixing it. Debugging is learning.
- Offer a "try it yourself" moment where useful (a curl call, a SQL query, a notebook cell).

**Finishing a phase**
- Recap: what was built, what was learned, what trade-offs remain.
- Write `docs/learning/phase-N.md` from the template in `docs/learning/README.md`, including 5 interview questions with answers.
- Update `docs/PROGRESS.md` and, if the system changed, `docs/ARCHITECTURE.md`.

## Infrastructure rule
The first time a concept appears, explain it: each new Dockerfile instruction, compose service, network, volume, healthcheck, env var, CI job and GitHub setting. After that, only explain what's new.

## Git and GitHub rule
- A branch per phase or feature (e.g. `phase-1/thin-rag`), conventional commits (`feat:`, `fix:`, `docs:`, `chore:`), and a PR per phase with a description.
- Explain each git/GitHub step the first time it comes up (branching, PRs, Actions, secrets, branch protection).
- **Commit, push or open PRs only after the user confirms.** Show the proposed commit message first.

## Honesty rule
Every number that may go on the resume (latency, cost, accuracy, recall, % savings) must be **measured** with the project's eval/benchmark harness and recorded in `docs/learning/` with how it was measured. Never assume a number, including the target claims in the original brief (~75% latency, ~85% cost).

## Safety and hygiene
- No secrets in git. Use `.env` (gitignored) plus a committed `.env.example`.
- Agents that execute SQL use a read-only role. External actions (webhooks, email) need human approval.
- Don't expand scope beyond the current phase without asking. Note ideas in PROGRESS.md under "Later".

## Repository map
- `CLAUDE.md`: this file
- `docs/ROADMAP.md`: phases, goals, candidate options, checkpoints
- `docs/PROGRESS.md`: where we are right now
- `docs/ARCHITECTURE.md`: system diagram and why each component exists
- `docs/decisions/`: ADRs, one per approved choice
- `docs/learning/`: per-phase learning notes and interview prep
- `docs/superpowers/specs/`: design docs
- Planned (created in Phase 0 after decisions): `apps/api`, `apps/web`, `infra/`, `evals/`, `notebooks/`

## Conventions
- **Git flow:** branch `phase-N/<slug>` from `develop`; PR into `develop`; `develop` reaches `main` by its own PR.
- **API:** FastAPI (ADR 0001).
- **Web:** Vite + React + TypeScript single-page app; all logic stays in the API (ADR 0002). Styling is Tailwind CSS v4 utility classes in the JSX (ADR 0026): no hand-written CSS beyond `@theme` tokens in `src/index.css`, no component or icon library.
- **Python:** uv for Python version, venv, dependencies and `uv.lock` (ADR 0003).
- **CI:** GitHub Actions (ADR 0004).
- **Database:** Postgres 18 + pgvector via `pgvector/pgvector:0.8.7-pg18` (ADR 0005); host port 5434.
- **DB access:** SQLAlchemy 2.0 async + psycopg 3 (ADR 0006).
- **Tests:** pytest + FastAPI TestClient on httpx2 (ADR 0007).
- **API server:** Uvicorn (ADR 0008); API on host port 8000.
- **Web → API:** browser calls `/api/*`; Vite dev proxy (local) or nginx (Compose) strips `/api` and forwards to the API (ADR 0009). Web on host port 8080.
- **Node:** npm, Node version in `.nvmrc` (ADR 0010).
- **Lint/format:** Ruff for Python (ADR 0011), oxlint for web (ADR 0012); run via pre-commit hooks (ADR 0013) and in CI.
- **Embeddings:** fastembed + `BAAI/bge-small-en-v1.5`, 384-dim, local (ADR 0014). Chunks use `passage_embed`, questions use `query_embed`.
- **LLM:** Gemini Flash via `google-genai`, behind our `LLMProvider` interface (ADR 0015). Key and model name in `.env` only.
- **PDF text:** pypdf (ADR 0016).
- **Streaming:** SSE over `fetch` (ADR 0017); nginx `/api/ask` has buffering off.
- **Migrations:** Alembic; API container runs `alembic upgrade head` on start (ADR 0018).
- **Vectors:** `pgvector` Python package, HNSW index with cosine distance (ADR 0019).
- **Uploads:** python-multipart (ADR 0020).
- **Jobs:** hand-rolled Postgres `jobs` table claimed with `FOR UPDATE SKIP LOCKED`; the running job renews its lease with a heartbeat, and every change to it checks `locked_by` (ADRs 0021, 0038).
- **Workers:** `worker-pdf` and `worker-media` (one image, `WORKER_KINDS`). Each is a small supervisor that starts `worker.py` when a job waits; that process loads the models and exits after `MODEL_IDLE_SECONDS`, which gives the RAM back (ADR 0038). Never import a model library, `worker` or `ingest.pipeline` from `supervisor.py`. Every container that runs models has a `mem_limit`.
- **PDF ingest:** in batches of `PDF_BATCH_PAGES`, each saved in `ingest_slices`, so a restart resumes and a waiting PDF gets its turn (ADR 0039). Recordings are transcribed in 10-minute pieces.
- **PDF layout:** Docling for tables, figures, OCR and bboxes (ADR 0022); pypdf stays as fallback/baseline.
- **Figures:** Gemini Flash vision via `LLMProvider` (ADR 0023).
- **Speech-to-text:** faster-whisper `small`, local (ADR 0024).
- **PDF viewer:** react-pdf with a bbox overlay (ADR 0025).
- **Keyword search:** Postgres full-text, generated `tsv` column + GIN index; fused with dense results by RRF (ADR 0027). `/search` and `/ask` take `mode=dense|keyword|hybrid` (default `dense` until measured).
- **Reranker:** `Xenova/ms-marco-MiniLM-L-6-v2` cross-encoder via fastembed behind a `Reranker` protocol; `mode=rerank` = top-20 hybrid candidates re-scored (ADR 0028). The API loads it with the first rerank question (ADR 0038).
- **Chunking:** small children are searched, their larger parents are read by the LLM (`parents` table, `chunks.parent_id`, ADR 0029); PDF chunks carry their section path (ADR 0030); video parents are cut at topic changes (ADR 0031). `/search` and `/ask` take `expand=false` to see the children.
- **Conversations:** memory = last `MEMORY_WINDOW_TURNS` turns verbatim + a rolling summary on the conversation (ADR 0032); follow-ups are condensed into a standalone query by Gemini Flash via `LLMProvider` before retrieval, skipped on the first turn, stored as `messages.condensed_query` (ADR 0033).
- **Document versions:** `POST /documents/{id}/versions`; a version is a full document with `version_of` → the previous one; chats move to it when it turns ready; the library hides superseded versions (ADR 0035). PDF versions re-parse only changed pages, matched by page fingerprint (`pages` table), with the heading seeded across runs (ADR 0036). Audio (MP3/WAV/M4A) and WebM use the video pipeline; files are typed by their bytes, never their name.
- **Auth:** own sessions in Postgres + Argon2 (ADR 0037). Every new private route takes `CurrentUser` and filters its SQL by `user_id`; another user's id answers 404.
- **Tests never call real models or the LLM:** use `FakeEmbedder` / `FakeLLM` via dependency overrides.
