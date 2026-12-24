# OmniLens AI: Roadmap

**Approach: thin working version first, then one AI domain per phase.**
Every phase ends with a demo you can show. Each new technology is added to solve a problem you've already seen in the app, so you learn *why* it exists, not just how to use it.

"Candidate options" below are starting points for the decision protocol in `CLAUDE.md`. **None are decided** until there's an ADR.

```mermaid
flowchart LR
  P0[P0 Foundations] --> P1[P1 Thin RAG]
  P1 --> P2[P2 Doc & video intelligence]
  P2 --> P3[P3 Hybrid search + rerank]
  P3 --> P35[P3.5 Conversations]
  P35 --> P4[P4 LLMOps & guardrails]
  P4 --> P5[P5 GraphRAG]
  P5 --> P6[P6 Multi-agent]
  P6 --> P7[P7 Fine-tuned SLM]
  P7 --> P8[P8 Real-time voice]
  P8 --> P9[P9 Deploy & showcase]
```

---

## P0: Foundations
- **Goal:** a repo, a dev environment and CI that every later phase builds on.
- **Why now:** without containers and CI, every later phase fights setup instead of teaching AI.
- **Build:** git + GitHub repo; monorepo layout (`apps/api`, `apps/web`, `infra/`, `docs/`, `evals/`, `notebooks/`); Docker Compose running Postgres + pgvector; "hello" API and web apps; a CI pipeline running lint + tests; pre-commit hooks; `.env.example`.
- **Candidate options:** API framework (FastAPI / Litestar / Django Ninja); web framework (Next.js / Vite+React / SvelteKit); Python tooling (uv / Poetry); CI (GitHub Actions is the default, compare it anyway).
- **Concepts:** compose networking, volumes, healthchecks; multi-stage Dockerfiles; CI triggers and caching; monorepo trade-offs.
- **Checkpoint:** `docker compose up` gives a web page that calls the API, which reads from Postgres. A PR passes CI.
- **Resume:** "Containerized monorepo with CI/CD on GitHub Actions."

## P1: Thin RAG slice
- **Goal:** upload a PDF, ask a question, get a streamed answer with page-level citations.
- **Why now:** this is the core loop every other feature improves. You'll see its limits firsthand.
- **Build:** plain text extraction → chunking → embeddings → pgvector → retrieve top-k → prompt the LLM → stream the answer with `[page N]` citations.
- **Candidate options:** PDF text (pypdf / PyMuPDF); embeddings (Gemini embeddings / local sentence-transformers like bge-small); LLM (Gemini Flash / Groq Llama); streaming (SSE / WebSocket).
- **Concepts:** what embeddings are, cosine similarity, chunk size and overlap, ANN indexes (HNSW vs IVFFlat), context windows, prompt grounding, token cost.
- **Checkpoint:** a working Q&A on your own PDF. **Write down its failures** (missed tables, wrong exact-match answers). They motivate P2 and P3.
- **Resume:** "End-to-end RAG pipeline with pgvector and streamed cited answers."

## P2: Document & video intelligence
- **Goal:** understand tables, figures and layout, cite exact regions, and ingest meeting videos.
- **Why now:** P1's plain text extraction loses tables and diagrams, and ingestion blocks the request.
- **Build:** layout-aware parsing with bounding boxes; a VLM to describe figures and charts; a PDF viewer that highlights the cited box; a background job queue so uploads don't block; MP4 → transcription with timestamps → "jump to second X" citations.
- **Candidate options:** parsing (Docling / Unstructured / Marker); VLM (Gemini Flash vision / Qwen-VL via a free endpoint); queue (Celery / Arq / Dramatiq + Redis); speech-to-text (faster-whisper local / Groq Whisper API).
- **Concepts:** document layout models, multimodal prompting, async job design (idempotency, retries), audio chunking and timestamp alignment.
- **Checkpoint:** a table answer cites and highlights the right box; a video answer jumps to the right second.
- **Resume:** "Multimodal ingestion (VLM + layout parsing + Whisper) with bounding-box and timestamp citations."

## P3: Hybrid search + reranking
- **Goal:** measurably better retrieval.
- **Why now:** dense search misses exact terms (IDs, part numbers, names). You'll have examples from P1 and P2.
- **Build:** **first** a small golden eval set (30–50 question → expected-chunk pairs) with recall@k and MRR. Then BM25 keyword search, fusion with dense results (Reciprocal Rank Fusion), and a cross-encoder reranker, measuring each step.
- **Candidate options:** keyword (Postgres full-text / ParadeDB pg_search / a Python BM25 library); reranker (bge-reranker local / Cohere rerank free tier / Jina).
- **Concepts:** sparse vs dense retrieval, RRF, bi-encoder vs cross-encoder, retrieval metrics, latency budgets.
- **Checkpoint:** a table showing the eval scores for dense → hybrid → hybrid + rerank.
- **Resume:** "Hybrid BM25 + vector retrieval with cross-encoder reranking; recall@5 improved from X to Y" (measured).

### Reranker design notes (pre-research, not a decision)
Written during P0 so P3 can start from them. The model gets chosen by ADR in P3, after the golden eval set exists.

- **Pattern (retrieve-then-rerank):** hybrid search returns the top ~50 candidates → a cross-encoder scores each `(query, chunk)` pair → the top 5–8 go to the LLM.
- **Why it ranks better:** a *bi-encoder* (what P1 uses) embeds the query and each chunk separately, so each chunk is squeezed into one vector before the question is known. A *cross-encoder* reads `[query] [SEP] [chunk]` together with full attention between every query token and every chunk token. It picks up negation, exact phrasing, and whether a chunk *answers* the question or only mentions the topic.
- **Why it's only a second stage:** nothing can be precomputed, so each query needs one forward pass per candidate. That's far too slow over the whole corpus but fine over 50 candidates.
- **Limits to remember:**
  - It can't fix recall: a chunk missing from the top-N stays missing. That's why hybrid search comes first.
  - Latency grows with N and with model size. Check the latency budget on a laptop CPU.
  - The input limit is usually ~512 tokens, so long chunks get cut off. This interacts with chunk size.
  - Scores aren't calibrated across queries. Tune any "relevant enough" threshold on the eval set.
  - API rerankers send document text off the laptop and have free-tier rate limits.
- **Candidates to compare:**
  | Candidate | Type | Notes |
  |---|---|---|
  | `cross-encoder/ms-marco-MiniLM-L-6-v2` | local, ~22M params | Fast on CPU, English only, a good first baseline |
  | `BAAI/bge-reranker-base` / `bge-reranker-v2-m3` | local, ~278M / ~568M | Stronger and multilingual, noticeably slower on CPU |
  | Cohere Rerank / Jina Reranker | hosted API | No local compute; trial-key rate limits; data leaves the machine |
  | LLM-as-reranker (Gemini Flash, listwise) | free LLM API | Useful baseline; costs tokens and is slower; teaches the trade-off |
- **What to measure:** recall@k, MRR and nDCG@5 for dense → hybrid → hybrid + rerank; p50/p95 rerank latency on the laptop CPU for N ∈ {20, 50, 100}; tokens sent to the LLM before and after. Record everything in `docs/learning/phase-3.md`. No assumed numbers.

## P3.5: Conversational RAG & workspaces
- **Goal:** multi-turn chats that remember context, survive a refresh, and each search only their own set of documents (PDF, video, audio).
- **Why now:** `/ask` is single-turn today. A follow-up like "and how does it compare to last year?" is searched word for word, and "it" matches nothing. The web keeps one answer and a refresh loses it. P3's golden set saturates (hit@5 = 1.000), and query rewriting is the next retrieval lever.
- **Core idea: a conversation is a workspace.** It owns its messages and its documents (`conversation_documents`). Retrieval is filtered to those documents, so chat B (PDF 2) never sees chat A (PDF 1). Reopening chat A later loads its history from Postgres and continues. A new PDF uploaded inside a chat is attached once its job finishes. An extended PDF becomes a **new version**: the chat moves to v2, and old answers keep citing v1 (citations store a snapshot of the source text).
- **Flow:** follow-up → (history? condense into a standalone query) → hybrid+rerank `WHERE document_id IN chat docs` → prompt = system + rolling summary + last N turns + chunks → stream → save the message, its sources and the condensed query → update the summary in the background.
- **Build:**
  1. ADRs (memory strategy, condenser model, retrieval router, web routing, document versioning)
  2. Migration 0007: `conversations`, `messages` (with `condensed_query`, `sources` snapshot, token counts), `conversation_documents`, `documents.version_of`/`version`
  3. Conversation CRUD; `/ask` takes `conversation_id` and saves turns (without one it works as today)
  4. Query condensation + rolling summary memory
  5. Web: conversation list, thread view, `/c/:id` URLs (refresh and back work)
  6. Attach/upload inside a chat + scope filter (+ a scope-leak test); audio uploads (test m4a, add MP3/WAV/WebM signatures, audio player)
  7. Document versions with incremental ingest (hash chunk text, reuse unchanged embeddings)
  8. Optimisations: skip retrieval when history suffices, sticky context (boost chunks cited last turn), per-document balanced retrieval fused with RRF
  9. Query transformation experiments: multi-query + RRF, HyDE (`rewrite=` toggle)
  10. Multi-turn evals, `docs/learning/phase-3.5.md`, PR
- **Candidate options:** memory (full history / sliding window / window + rolling summary); condenser (main Gemini Flash / smaller Groq model); router (rules / LLM classifier); web routing (hand-rolled / React Router); versioning (new document row / version chain).
- **Concepts:** coreference in follow-ups, query drift, bounded memory and token growth, HyDE, multi-query fusion, conversation-level evals, prompt caching of a stable prefix.
- **Checkpoint:** a multi-turn golden set (~15 dialogues with pronoun follow-ups, a document switch and a return to an old chat), plus a table for raw follow-up vs condensed query vs multi-query vs HyDE: hit@k, judge correctness, scope-leak rate (must be 0), tokens per turn at turns 1/5/10, p50 latency.
- **Resume:** "Conversational RAG with per-chat document workspaces, query condensation and bounded memory; follow-up hit@5 X → Y" (measured).

## P4: LLMOps & guardrails
- **Goal:** see inside every request and catch bad answers automatically.
- **Why now:** from here on, every phase should be measurable and debuggable. *(Moved earlier than in the original brief on purpose.)*
- **Build:** tracing for every LLM/retrieval call; automated faithfulness/relevance evals running in CI; a prompt-injection guardrail; a "System Telemetry & Trust" drawer in the UI (tokens, cost, latency breakdown, scores).
- **Candidate options:** tracing (Langfuse self-hosted / Arize Phoenix / OpenTelemetry only); evals (RAGAS / DeepEval / promptfoo); guardrails (LLM Guard / NeMo Guardrails / custom classifier).
- **Concepts:** traces and spans, LLM-as-judge and its biases, eval datasets as regression tests, injection attack patterns.
- **Checkpoint:** a PR that makes answers worse fails CI; the drawer shows a live trace.
- **Resume:** "LLMOps with tracing, CI-gated RAG evals and prompt-injection guardrails."

## P5: GraphRAG & knowledge map
- **Goal:** answer questions that need connecting facts across documents, and visualize them.
- **Why now:** chunk retrieval can't answer "which tools depend on X, and who owns them?"
- **Build:** entity and relation extraction during ingestion → graph DB; multi-hop graph queries combined with vector retrieval; an interactive graph UI; "white-space" gap detection.
- **Candidate options:** graph DB (Neo4j Community / Apache AGE in Postgres / Memgraph); extraction (LLM JSON extraction / LangChain graph transformers / Microsoft GraphRAG); UI (react-force-graph / Cytoscape.js / Sigma.js).
- **Concepts:** property graphs, Cypher, entity resolution, community detection, local vs global GraphRAG.
- **Checkpoint:** a multi-hop question that plain RAG gets wrong and GraphRAG gets right (shown in the evals).
- **Resume:** "GraphRAG over Neo4j with LLM entity extraction and an interactive knowledge graph."

## P6: Multi-agent "Deep Research & Action"
- **Goal:** complex goals broken into steps by cooperating agents.
- **Why now:** single-shot RAG can't plan, query data or take actions.
- **Build:** planner agent; SQL/data analyst (read-only DB role, generates charts); researcher (internal graph + web search); action agent that drafts reports or calls webhooks **after human approval**. **Excel/CSV uploads:** rows go into a read-only table the SQL analyst queries (sums and filters need SQL, not embeddings), plus per-sheet markdown chunks for lookup questions.
- **Candidate options:** orchestration (LangGraph / CrewAI / plain function-calling loop); web search (Tavily free / Brave Search free / DuckDuckGo); charts (Vega-Lite / Recharts / Plotly).
- **Concepts:** tool calling, agent state machines, checkpoints and interrupts (HITL), SQL safety, agent failure modes and loops.
- **Checkpoint:** one goal runs end to end, with a visible plan, a chart and an approved Slack/GitHub webhook.
- **Resume:** "Multi-agent system on LangGraph with tool use, safe SQL and human-in-the-loop actions."

## P7: Fine-tuned small model (Fast/Eco mode)
- **Goal:** a cheap, fast model for structured tasks (entity JSON, SQL).
- **Why now:** P5 and P6 make many repetitive LLM calls. You'll have real traces and costs from P4.
- **Build:** a distillation dataset from logged big-model outputs; LoRA fine-tune of a ~3B model in Colab; local serving; a UI toggle between Fast/Eco and Deep with live cost and latency.
- **Candidate options:** training (Unsloth / Hugging Face PEFT+TRL / Axolotl); base model (Qwen2.5-3B / Llama-3.2-3B / Phi-3.5-mini); serving (Ollama with GGUF / llama.cpp server / vLLM, which needs a GPU).
- **Concepts:** LoRA/QLoRA, quantization, distillation, overfitting, comparing models with the same evals.
- **Caveat:** on a CPU-only laptop the local 3B model may be *slower* than a free cloud API. Measure honestly and report what you find, which is a good interview story either way.
- **Checkpoint:** an eval table comparing the fine-tuned SLM with the base model and the cloud LLM on accuracy, latency and cost.
- **Resume:** "LoRA-fine-tuned 3B model for extraction/SQL; X% lower latency and Y% lower cost at Z% accuracy" (measured).

## P8: Real-time voice
- **Goal:** an interruptible voice conversation with your workspace.
- **Why now:** everything it needs (search, graph, agents) already exists, so voice is a new interface on top.
- **Build:** browser mic → streaming transport → voice activity detection → streaming STT → existing agent/RAG → streaming TTS → barge-in (the user interrupts and playback stops).
- **Candidate options:** transport (WebSocket / WebRTC via LiveKit / Pipecat); VAD (Silero / WebRTC VAD); STT (faster-whisper / Deepgram free credit); TTS (Piper / Kokoro / browser speechSynthesis).
- **Concepts:** audio frames and sample rates, latency budget per stage, turn-taking, backpressure.
- **Checkpoint:** an end-to-end voice demo with measured time-to-first-audio.
- **Resume:** "Full-duplex voice assistant with VAD, streaming STT/TTS and barge-in."

## P9: Deploy & showcase
- **Goal:** a public demo and a portfolio-ready repo.
- **Build:** free-tier deployment (some heavy parts may stay local and be shown in video); polished README with an architecture diagram; a 3–5 minute demo video; final resume bullets from the measured numbers.
- **Candidate options:** hosting (Fly.io / Render / Hugging Face Spaces / Railway); managed DBs (Neon / Supabase / Neo4j AuraDB Free).
- **Checkpoint:** a link and a video you'd send to a recruiter.
