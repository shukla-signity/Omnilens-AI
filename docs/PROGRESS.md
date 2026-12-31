# Progress

**Current phase:** accounts (branch `phase-9/auth`, brought forward from P9), then deployment. P1 to P3.5 are merged into `main`. P3's remaining eval work and P3.5's multi-turn evals are still deferred.
**Last updated:** 2026-12-28

## Hardening (in progress, branch `phase-9/hardening` on top of `phase-9/ingest-memory`; notes in `docs/learning/hardening.md`)
From the 2026-12-28 audit. Order: A (bugs), B (infra), D (web), C (optimisation), E1 (P4 LLMOps).
- [x] A1-A5, A11 (connection held during streams, concurrent questions, unsaved failed answers, old versions searched, unstorable characters, forged sources); migration 0012, ADR 0040
- [x] Committed (not pushed)
- [ ] Apply to the local stack (rebuild all images, recreate `db`; migrations 0012-0014; back up first)
- [x] B1, B3, B6, B9 (Dockerfile cache, logs and Postgres limits, nginx gzip/headers/limits, job indexes and purge; migration 0013). Checked on a separate test stack, not yet on the local one
- [ ] From B6, left out: unprivileged nginx image; real client IP behind a proxy (with the deploy work)
- [x] A6-A10, A12, B5 (version rules, crash-loop and hang detection, rate-limit waiting, resumable recordings, batched saves, small items; migration 0014). Checked on a separate test stack
- [ ] Left out from A12: citation check does not know which document (needs a new citation format, with the evals in P4)
- [ ] B2, B4, B7, B8, D, C, P4. B10 goes with the deploy work

## Accounts (in progress, ADR 0037; notes in `docs/learning/auth.md`)
- [x] Sign up (invite code), login, logout; owner on documents and chats; web login pages; nginx rate limit
- [x] 369 unit tests, including cross-user isolation (mutation-checked)
- [x] Applied to the local stack (2026-12-26): owner account created, it owns all 8 documents and the chat
- [x] Committed and pushed (`d70e7ab`)
- [ ] PR into `develop`
- [ ] Deployment: compare free hosting options (app needs more memory than most free tiers give)

## Models on demand (in progress, branch `phase-9/ingest-memory` on top of `phase-9/auth`; ADRs 0038-0039, notes in `docs/learning/ingest-memory.md`)
- [x] Job ownership and heartbeat lease (migration 0011); supervisor + worker process; `worker-pdf` and `worker-media` with RAM limits
- [x] PDFs in saved batches of pages; recordings in 10-minute pieces; reranker loaded on first use
- [x] Measured before and after with `evals/ram/measure.py` on a separate test stack
- [ ] Repeat the before/after runs (3 each) before citing a number; most are single runs
- [x] Applied to the local stack (2026-12-28): migration 0011, `worker` replaced by `worker-pdf` and `worker-media`; database and uploads backed up first, same row counts and chunk checksum after
- [ ] Upload a PDF and a recording on the local stack to check the new workers there (so far only checked on the test stack)
- [x] Committed (`9b1818c`)
- [ ] Push, PR into `develop` (after the accounts PR)

## Done
- [x] Project direction, learning approach and roadmap agreed (see `docs/superpowers/specs/2026-12-17-omnilens-learning-roadmap-design.md`)
- [x] `CLAUDE.md`, `ROADMAP.md`, `ARCHITECTURE.md`, ADR and learning templates written

## P0 (complete, merged in PRs #2 and #3; notes in `docs/learning/phase-0.md`)
- [x] Everything on the P0 checklist, CI green on `develop`
- [ ] Optional: branch protection on `develop` (require the 4 CI checks)

## Next (P1)
- [x] Concept primer, ADRs 0014-0020 (embeddings, LLM, PDF, streaming, Alembic, pgvector/HNSW, uploads)
- [x] 1. Schema with Alembic (documents, chunks, HNSW index); migrations run on API container start
- [x] 2. PDF extraction + chunking (pure functions, 25 tests incl. mutation-checked chunker)
- [x] 3. Embeddings + `POST /documents` ingest + `GET /documents` (fastembed bge-small, volumes `models` and `uploads`, 40 tests, isolated test DB)
- [x] 4. Retrieval + `GET /search` (HNSW + iterative scan; regression test for the post-filter trap; 53 tests)
- [x] 5. LLM + `POST /ask` over SSE (code + tests done; real-key run pending: needs `GEMINI_API_KEY` in `.env`)
- [x] 6. Web UI: upload, ask, streamed answer, sources (browser run with a real key pending)
- [x] 7. Evals: `evals/run_retrieval.py` written; manual check of 20 questions, 20 correct (owner, 2026-12-18). Harness numbers (hit@k, MRR, latency) still unrecorded, so nothing citable yet
- [x] 8. CI updates, `docs/learning/phase-1.md` written
- [ ] 9. Update `docs/ARCHITECTURE.md`, then open PR `phase-1/thin-rag` → `develop` (waiting for user to confirm commit and push)

## P2 (in progress)
- [x] ADRs 0021-0025 approved (Postgres queue, Docling, Gemini vision, faster-whisper, react-pdf)
- [x] 1. Schema (migration 0002, 8 tests, up+down verified): chunk `kind`/`bbox`/`start_s`/`end_s`, `jobs` table
- [x] 2. Queue + worker service; upload returns 202; UI polls status (`jobs.py`, `worker.py`, `ingest/pipeline.py`; 102 tests; end-to-end checked through nginx). Known loss: the P1 "empty pages" count in the upload response is gone (now only in the worker log) until Docling/VLM make scans searchable in steps 3-4
- [x] 3. Docling parsing: tables as markdown + bboxes (`ingest/layout.py`, `chunk_blocks`; 115 tests + 4 real-Docling integration tests; worker image has CPU torch + fonts; ~4.9 s/page warm, measured on a 1-page PDF only, benchmark a real PDF in step 8)
- [x] 4. VLM figure descriptions and scanned pages (`ingest/vision.py`, migration 0003 adds chunk kind `scan`; 129 tests + 7 real-Docling integration tests; checked live with Gemini on a scan and a chart)
- [x] 5. bbox citations + react-pdf highlight (`kind`/`bbox` in `/search` and `/ask` sources; `GET /documents/{id}/file` with Range/206; lazy-loaded `PdfViewer.tsx` draws the box with CSS percentages; clickable `[page N]` badges; nginx `.mjs` MIME fix for the pdf.js worker; 134 tests; checked in headless Chrome through nginx on the synthetic table PDF: overlay at exactly the stored fractions)
- [x] 6. Video: faster-whisper + PyAV, time-window chunks (`ingest/transcribe.py`, `ingest/video.py`, `ingest_video` job; upload streams to disk and sniffs PDF vs MP4; `/search` and `/ask` sources carry `start_s`/`end_s`; 182 tests; checked live: a synthetic 37 s spoken MP4 through nginx → worker → search. Decoder is PyAV (ADR 0024 addendum), pinned `av<19` because PyAV 19 broke faster-whisper 1.2.1; a real-decoder test guards the pin)
- [x] 7. Video citations, player seeks (sources labelled `time="mm:ss"`; model cites `[mm:ss]`; `cited_times`/`invalid_times` in the `done` event; `VideoPlayer.tsx` seeks via `currentTime` over Range requests; windows now 30 s; 202 tests; checked in headless Chrome with real Gemini: badge click seeks to 25 s / 45 s in the same `<video>`, re-seeks after scrubbing)
- [x] 7b. Per-sentence video timestamps + UI redesign (2026-12-20). Bug: a summary cited `[00:00]` for everything because a chunk kept only its start time. Fix: migration 0004 `chunks.segments` (jsonb, one `{s,e,t}` per sentence), prompt shows `[mm:ss] sentence` lines, `POST /documents/{id}/reprocess`, `GET /documents/{id}/transcript`. Real Gemini now cites 00:02 / 00:14 / 00:26 on `meeting.mp4` (true topic starts 0 / 14.2 / 26.7). UI rebuilt with React components + Tailwind v4 (ADR 0026): 3-pane layout, follow-system dark mode, clickable `[mm:ss]` chips, per-sentence times in source cards, transcript panel that follows the video. 219 tests; checked in headless Chrome (dark/light/phone)
- [x] 8. Evals: verified by hand by the owner (2026-12-20): table citation highlights the right box, video citation jumps to the right second. **Harness numbers not recorded**, so nothing from P2 is citable yet; the golden set and measurements move to P3 step 1 (same treatment as P1 step 7)
- [x] 9. CI (compose-smoke now checks upload = 202 and non-PDF = 415; the worker already starts in `compose up --wait`), `docs/learning/phase-2.md`, ARCHITECTURE "after P2" (also fixed the stale Redis lines: ADR 0021 uses Postgres). PR `phase-2/doc-video-intelligence` → `develop`: waiting for the user to confirm commit and push

## P3 chunking upgrade (2026-12-24, code committed and pushed to `origin/phase-3/hybrid-rerank` as `1bbe01b`, `52d7a00`, `c6ea8be`; NOT deployed to the live stack)
- [x] Parent-child chunking (ADR 0029, migration 0006), heading-aware PDF chunks (ADR 0030), topic-segmented video parents (ADR 0031). 276 tests pass (267 unit + 9 real Docling/Whisper).
- [x] Measured on a SCRATCH database (real embedder, real Docling, stored transcripts; live stack untouched). `evals/p3/results/{baseline,step1,step2,step3}-rerank.json`: context hit@5 1.000 throughout (set too easy to rank strategies), hit@1 0.915 -> 0.894, MRR 0.947 -> 0.934 (about 1 question), video answer fully inside one source 55% -> 58% (n=33). Not a measured win yet: the answer-correctness judge is the missing piece.
- [ ] Live stack still has the old chunks. To apply: rebuild `api` and `worker` images, then `POST /documents/{id}/reprocess` per document. **Wait until `aws-general.pdf` finishes in the worker** (Docling had been on it for 3 h at page ~1,800; recreating the worker kills it).
- [ ] **Deferred (owner decision 2026-12-24, moved on to P3.5):** harder golden questions + Gemini judge (correctness, faithfulness); a second meeting video to check the topic cuts; `docs/learning/phase-3.md`. Consequence: **no P3 number is citable yet** (dense vs hybrid vs rerank is unmeasured on a set that can separate them). The judge is still needed for the P3.5 checkpoint, so it gets built in P3.5 step 10 at the latest.

## P3 prerequisites (measure first, from P2)
- [~] Golden set (`evals/p3/golden.jsonl`): 51-question DRAFT + harness `evals/p3/run_eval.py` + baseline for the 4 retrieval modes written (2026-12-24). Pending: owner review, harder questions (hit@5 is already 1.000, so it cannot rank chunking strategies), no scan questions yet
- [ ] Docling s/page on a real multi-page PDF (only a 1-page synthetic one measured: ~4.9 s)
- [ ] Whisper real-time factor on a real 10+ minute video (only a 37 s synthetic clip: 0.20)
- [ ] Window size 15 / 30 / 60 s compared on retrieval only
- [ ] pypdf vs Docling baseline per chunk kind (`PDF_PARSER=pypdf` gives the P1 path)

## Open questions
- P1 PR (`phase-1/thin-rag` → `develop`) is not merged yet. Once it is, rebase P2 onto `develop`.

## P3.5 (in progress, branch `phase-3.5/conversations`; design in `docs/ROADMAP.md` → P3.5)
- [x] 1. ADRs 0032 (window + rolling summary) and 0033 (condense with Gemini Flash via `LLMProvider`)
- [x] 2. Migration 0007: `conversations`, `messages` (condensed query, sources snapshot), `conversation_documents` (6 schema tests, down/up verified)
- [x] 3. `/conversations` CRUD + attach/detach; `/ask` takes `conversation_id`, saves both turns, searches only the chat's documents (empty chat = nothing). Scope-leak test mutation-checked (`55d0513`)
- [x] 4. `memory.py`: follow-ups condensed before search (skipped on turn 1 and in empty chats; falls back to the question on error/odd output), answer prompt gets a `<conversation>` block, rolling summary updated in a background task after the response, retried if it fails. 295 tests, mutation-checked. **Not yet run against real Gemini** (needs the API rebuilt with migration 0007)
- [x] 5. Web (ADR 0034, hand-rolled History API router): chat list in the sidebar (new, open, delete), thread view with every turn, "Searched for: …" under rewritten follow-ups, rewrite time in the timings line, `/c/:id` URLs (refresh, bookmarks, back/forward). First question creates the chat with the selected document or all ready ones. API fix found in the real run: `timings_ms.condense` is now null when no rewrite ran. Checked in headless Chrome on a scratch DB with real Gemini: two chats, switch, reload restores history, follow-up after reload still resolves "it", back button, no scope leak, phone width. Real rewrites seen: "And what about batteries?" -> "What is the warranty length for laptop batteries?"; "How do I claim it?" -> "How do I claim the laptop warranty" (single runs, not a measurement). Known nit: the scope chip truncates at phone width
- [x] 6. Attach/upload inside a chat + audio (migration 0008: `media_type` 'audio', `documents.mime_type`). Upload check now recognises MP3 (ID3 or frame sync), WAV (RIFF/WAVE), M4A (ftyp audio brand), WebM/MKV (EBML magic); still rejects everything else (xlsx = 415). Audio uses the video transcription pipeline; the file endpoint sends the real MIME type. `POST /documents` takes `conversation_id` (attaches at once; a duplicate upload into another chat is linked, not copied). Web: "Searching in" chip bar with remove (×), Add menu (upload a new file or add an existing one), audio player with transcript. 311 unit tests + 4 real-encoder tests (MP3/WAV/M4A/WebM written by PyAV, sniffed and decoded by real Whisper). Checked in headless Chrome with real Gemini and the meeting clip as MP3: uploaded inside a chat, ready in ~12 s on this laptop (one run, includes model load), answer cited 00:02/00:14/00:26, the chip opened the audio player at 00:02; removing a PDF stopped it being searched (model said "I don't know"); the chat's document set survives a reload. Nit: source cards show a video icon for audio (sources don't carry media_type)
- [x] 6b. Delete a document (owner request, 2026-12-24): `DELETE /documents/{id}` removes chunks, parents and chat links (ON DELETE CASCADE), its queued jobs (they reference the document through JSON, so nothing cascades to them), then the file after the commit. 409 while the worker is processing it (row locked with `FOR UPDATE` during the check). Chats keep their history and source snapshots; citations to the deleted file can no longer open it. Web: trash button per document with a confirm that says so; the open chat's chips and side panel update. 316 unit tests; checked in headless Chrome (cancel keeps it, delete removes it from the library, the chat and disk, survives a reload)
- [x] 7. Document versions (ADR 0035) + page-level incremental ingest (ADR 0036). Migration 0009: `documents.version_of`/`version`, `pages` (fingerprint, heading at the end of the page). `POST /documents/{id}/versions` (404 unknown, 409 superseded or identical file, 415 wrong kind and no orphan file); chats move to the new version in the transaction that marks it ready; library hides superseded versions; old citations still open v1. `ingest/incremental.py` (pure: fingerprint, match by content so inserted pages only renumber, runs, sub-PDF, heading seed). Web: upload-new-version button, `v2` badge, open chat's chips follow the switch. 333 unit tests (reuse and heading seeding mutation-checked); browser check: v2 log `parsed_pages=1 reused_pages=3`, chat switched, new turn cites v2 page 4, old turn still cites v1.
  - **Measured (one run, this laptop; scripts in `evals/p35/`, repeat before citing):** time split of the real `aws-general.pdf` ingest from the worker log (3,853 pages): Docling 23,597 s (96.4%), embed 647 s (2.6%), store 13.5 s; pypdf fingerprinting the same file 253 s (65.6 ms/page, 154 MB peak) = about 1.1% of the parse. Real Docling on `Data Engineering Explained Simply.pdf` (v1 = 38 pages, v2 = +1 page): full v1 parse 188.4 s, full v2 180.2 s, incremental v2 15.1 s (fingerprint both + parse 1 page); page 39's blocks and seeded heading ("28. Glossary") identical to the full parse
  - Known limits: videos/audio are versioned but re-transcribed whole; documents ingested before migration 0009 have no fingerprints, so their first new version is parsed in full; a reused page keeps its old heading if an earlier heading was renamed; deleting the newest version does not move chats back
- Today `/ask` has **no conversation memory**: one question per request, the web keeps one answer, a refresh loses it. Uploads accept PDF and MP4/MOV only (m4a probably passes the `ftyp` sniff, untested); Excel lands in P6.

## Later (ideas, not in the current phase)
- **Show progress on long PDFs** ("page 340 of 3,853"): `ingest_slices` already knows it.
- **pypdf for simple text PDFs:** much lighter than Docling, but it loses tables, headings and highlight boxes. Measure answer quality with the evals before routing anything to it.
- **AI topics to add later (2026-12-24 review):** MCP server exposing search/ask as tools (P6); agentic / corrective RAG (P6); semantic cache + model fallback Gemini → Groq (P4); indirect prompt injection from uploaded docs + PII redaction (P4); per-user ACL retrieval with Postgres RLS (P4/P9); embedding fine-tuning on the golden set (P7 option); ColPali-style visual retrieval (needs a GPU, Colab only).
- **P2 step 8: window size no longer limits jump precision.** A citation now carries the time of the exact sentence (segments), so 30 s windows only affect retrieval context. Step 8 can compare window sizes (15/30/60 s) on retrieval quality alone. Videos processed before migration 0004 have no `segments` until reprocessed (the sidebar has a reprocess button per document).
- **Web: no component tests yet.** The UI is verified with headless-Chrome scripts, not a committed test suite. A regression of this kind (the PDF box off by 32 px after a refactor) was caught only because the script compares the box with the API's stored fractions. Worth a small Playwright test in CI if the UI keeps growing.
- **P2 step 7 lesson: models write citation lists.** Gemini wrote `[00:25, 00:45]` (several times in one bracket); the first parser only took one, so the citation silently vanished. Both ends (`prompting.py`, `App.tsx`) now accept `, ; & - and`; the prompt also asks for one time per bracket. Real-model output is the test that matters: add citation-format checks to the step 8 evals.
- **P2 step 6 measurements (one synthetic 37 s clip, 1 CPU-only laptop; not citable as a benchmark):** `small` int8 transcribed it in 7.4 s, real-time factor 0.20 (about 5x faster than playback), model load ~2 s warm, first download ~140 s. Re-measure on a real 10+ minute meeting in step 8 before putting any number on a resume.
- **Video formats:** only ISO-base-media files (MP4, MOV: `ftyp` header) are accepted. WebM/MKV (what screen recorders often produce) are rejected with 415 until we add their signature; PyAV could read them.
- **Upload size is enforced twice:** nginx caps the body at 210 MB; the API then applies 25 MB (PDF) / 200 MB (video). Starlette has already spooled the whole body to disk before the API sees it, so the API check saves storage, not bandwidth.
- **P2: citations are page-level.** The LLM cites `[page N]`; a badge opens the best-ranked source on that page. When two sources share a page, the badge can't say which one the model meant. Option: cite `[source n]` instead and map n → chunk (a prompt + parser change; measure citation accuracy before/after in evals).
- ~~nginx DNS caching~~ **Fixed 2026-12-19** (it bit after a rebuild gave the API a new IP): `resolver 127.0.0.11 valid=10s` + the upstream in a variable + an explicit `rewrite` for the `/api` prefix. Verified by forcing the API onto a new IP: nginx followed without a restart.
- **P2: vision retry cost.** A job that fails on a vision quota error re-runs Docling and the vision calls that already succeeded. Cache descriptions per (document, image hash) if the free-tier quota makes this hurt.
- **P2: figure context.** Pass the paragraph before a figure to the vision model so "see the chart below" ties to the description. Fix if it bites: `resolver 127.0.0.11` + a variable in `proxy_pass`.
- **P1: nginx and streaming.** nginx buffers proxied responses by default; streamed LLM tokens need `proxy_buffering off` and a reviewed `proxy_read_timeout` on the streaming route.
- **P3: cross-encoder reranker.** Pros/cons, candidates and the measurement plan are in `ROADMAP.md` → P3 → "Reranker design notes". The model gets chosen by ADR in P3, after the golden eval set exists.
- **P1 failures log (seed for `docs/learning/phase-1.md`; confirm with real evals before claiming).** Observed while building step 2:
  - Tables flatten: `Item   Price   Qty` becomes `Item Price Qty`, so column alignment is gone and a number's meaning depends on its position. (P2: layout-aware parsing / vision model.)
  - Pages with no extractable text (scans) produce zero chunks and are silently invisible to search. (P2: OCR / vision.) The ingest endpoint should at least report how many pages had no text.
  - Hyphenated line breaks (`exam-\nple`) are not rejoined, so the word is split in the embedding input.
  - Nearest-neighbour search has no built-in "irrelevant" cutoff. With the real model, a good match scored cosine distance 0.31-0.40 and the gibberish query "xyzzy plugh" still scored 0.54-0.67 against the same three passages. Retrieval always returns k chunks, so the prompt must make the LLM say "I don't know", and P3 may need a distance threshold (measure it, don't guess).
  - Ingestion is synchronous: the upload request waits for extract + embed + store. Tiny PDFs take ~0.1 s; measure a 100-page PDF in step 7 and note the wait (motivates the P2 queue).
  - HNSW + a `WHERE` filter can return **zero rows** (the index yields its ~40 globally nearest chunks, the filter discards them). Only happens when the planner picks HNSW: in a probe, a filtered document with 10-100 chunks next to a 3,000-chunk one was fine, 300+ chunks (about 9% of the table) returned 0. Fixed with `hnsw.iterative_scan = strict_order` (see `retrieval.py`); the bug would have appeared and vanished as the data grew.
