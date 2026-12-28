# Architecture Decision Records (ADRs)

One file per approved technology or design choice, written after the user approves it (see the decision protocol in `CLAUDE.md`). Copy `0000-template.md` and number sequentially.

ADRs are never deleted. If a choice changes, write a new ADR and mark the old one "Superseded by NNNN".

## Index
| # | Decision | Phase | Status |
|---|---|---|---|
| [0001](0001-api-framework-fastapi.md) | API framework: FastAPI | P0 | Accepted |
| [0002](0002-web-framework-vite-react-ts.md) | Web framework: Vite + React + TypeScript | P0 | Accepted |
| [0003](0003-python-tooling-uv.md) | Python tooling: uv | P0 | Accepted |
| [0004](0004-ci-github-actions.md) | CI: GitHub Actions | P0 | Accepted |
| [0005](0005-postgres-pgvector-image.md) | Database image: pgvector/pgvector:0.8.7-pg18 | P0 | Accepted |
| [0006](0006-db-access-sqlalchemy-psycopg.md) | Database access: SQLAlchemy 2.0 (async) + psycopg 3 | P0 | Accepted |
| [0007](0007-test-runner-pytest.md) | Test runner: pytest | P0 | Accepted |
| [0008](0008-asgi-server-uvicorn.md) | ASGI server: Uvicorn | P0 | Accepted |
| [0009](0009-same-origin-api-proxy.md) | Browser → API: same-origin `/api` proxy (Vite dev proxy + nginx) | P0 | Accepted |
| [0010](0010-node-package-manager-npm.md) | Node package manager: npm | P0 | Accepted |
| [0011](0011-python-lint-format-ruff.md) | Python lint and format: Ruff | P0 | Accepted |
| [0012](0012-web-lint-oxlint.md) | Web lint: oxlint | P0 | Accepted |
| [0013](0013-git-hooks-pre-commit.md) | Git hook runner: pre-commit | P0 | Accepted |
| [0014](0014-embeddings-fastembed-bge-small.md) | Embeddings: fastembed + bge-small-en-v1.5 | P1 | Accepted |
| [0015](0015-llm-gemini-flash-behind-interface.md) | LLM: Gemini Flash behind our own interface | P1 | Accepted |
| [0016](0016-pdf-text-pypdf.md) | PDF text extraction: pypdf | P1 | Accepted |
| [0017](0017-streaming-sse-over-fetch.md) | Answer streaming: Server-Sent Events over fetch | P1 | Accepted |
| [0018](0018-migrations-alembic.md) | Schema migrations: Alembic | P1 | Accepted |
| [0019](0019-vector-search-pgvector-hnsw.md) | Vector search: pgvector Python package + HNSW index | P1 | Accepted |
| [0020](0020-file-uploads-python-multipart.md) | File uploads: python-multipart | P1 | Accepted |
| [0021](0021-job-queue-postgres-skip-locked.md) | Background jobs: hand-rolled Postgres queue (`SKIP LOCKED`) | P2 | Accepted |
| [0022](0022-pdf-layout-docling.md) | PDF layout parsing: Docling | P2 | Accepted |
| [0023](0023-vlm-gemini-flash-vision.md) | Figure understanding: Gemini Flash vision | P2 | Accepted |
| [0024](0024-speech-to-text-faster-whisper.md) | Speech-to-text: faster-whisper `small` (local) | P2 | Accepted |
| [0025](0025-web-pdf-viewer-react-pdf.md) | Web PDF viewer: react-pdf | P2 | Accepted |
| [0026](0026-web-styling-tailwind.md) | Web styling: Tailwind CSS v4 | P2 | Accepted |
| [0027](0027-keyword-search-postgres-fts.md) | Keyword search: Postgres full-text (`tsvector` + GIN) | P3 | Accepted |
| [0028](0028-reranker-minilm-fastembed.md) | Reranker: ms-marco-MiniLM-L-6 cross-encoder via fastembed | P3 | Accepted |
| [0029](0029-parent-child-chunking.md) | Parent-child (small-to-big) chunking | P3 | Accepted |
| [0030](0030-heading-aware-chunking.md) | Heading-aware chunking for PDFs | P3 | Accepted |
| [0031](0031-topic-segmentation-video.md) | Topic segmentation for video parents | P3 | Accepted |
| [0032](0032-conversation-memory-window-summary.md) | Conversation memory: sliding window + rolling summary | P3.5 | Accepted |
| [0033](0033-query-condensation-gemini.md) | Query condensation with Gemini Flash via `LLMProvider` | P3.5 | Accepted |
| [0034](0034-web-routing-history-api.md) | Web routing: hand-rolled History API hook | P3.5 | Accepted |
| [0035](0035-document-versions-chain.md) | Document versions as a chain of documents | P3.5 | Accepted |
| [0036](0036-page-level-incremental-ingest.md) | Page-level incremental ingest by fingerprint | P3.5 | Accepted |
| [0037](0037-auth-sessions-argon2.md) | Authentication: own sessions + Argon2 password hashes | P9 | Accepted |
| [0038](0038-worker-supervisor-child-process.md) | Models on demand: supervisor + worker process per job type | P9 | Accepted |
| [0039](0039-pdf-batches-with-checkpoints.md) | PDF ingest in saved batches of pages | P9 | Accepted |
| [0040](0040-pending-answer-status.md) | One answer at a time per chat: message status, not a long lock | P9 | Accepted |
