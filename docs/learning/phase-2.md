# Phase 2: Document & video intelligence

## What we built
Uploads no longer block, tables and figures are understood, scanned pages are searchable, and citations point to an exact place: a highlighted box on a PDF page, or a second in a video. Pipeline: upload saves the file and a `jobs` row and answers 202 → a worker claims the job → PDFs go through Docling (layout, tables as markdown, bounding boxes) with Gemini vision describing figures and scanned pages; videos go through faster-whisper (sentence timestamps) and are grouped into 30 s windows → chunks are embedded and stored with `kind`, `bbox`, `start_s`/`end_s` and per-sentence `segments` → `/ask` cites `[page N]` or `[mm:ss]` → the React UI draws the box in a PDF viewer or seeks the video player. The UI was rebuilt with React components and Tailwind v4. PR: `phase-2/doc-video-intelligence` → `develop` (link added when opened).

## Concepts (in my own words)
- **Job queue in Postgres (`FOR UPDATE SKIP LOCKED`):** a `jobs` table is the queue. A worker claims one row with `SELECT ... FOR UPDATE SKIP LOCKED`, which locks it and makes other workers skip it instead of waiting. The claim and the status update are transactional, so a job is never taken twice. Chosen over Redis/Celery because one fewer service and the job row commits in the same transaction as the document row.
- **202 Accepted + polling:** the request only promises the work is queued. The UI polls `GET /documents/{id}` for `queued → processing → ready/failed`.
- **Document layout models (Docling):** pypdf gives a stream of characters. A layout model looks at the page as an image, finds regions (paragraph, table, figure, heading), reads table structure into rows and columns, and returns each region's bounding box. That is why a table survives as markdown and why a citation can carry a box.
- **Bounding box as fractions of the page:** stored as 0-1 fractions, not pixels, so the same box is drawn at any zoom (CSS percentages over the rendered page).
- **VLM (vision-language model):** a chat model that accepts images. We send a cropped figure (or a whole scanned page) and ask for a description or the page text. The text is then embedded like any chunk, which makes charts and scans searchable. It costs free-tier quota, hence the `MAX_VLM_CALLS` cap per document.
- **Speech-to-text with timestamps (Whisper):** the model returns segments with start/end seconds. We keep one record per sentence (`segments`), then group sentences into 30 s windows for retrieval.
- **Retrieval granularity vs citation precision:** the window is the unit that gets embedded and retrieved; the sentence is the unit that gets cited. Keeping both is what let a citation jump to 00:14 instead of the window start.
- **Citation by page vs by region:** the model only writes `[page N]`; the app maps the badge to the best-ranked source on that page and highlights its bbox. Known limit: two sources on one page are ambiguous.
- **HTTP Range requests (206):** the browser asks for byte ranges of the file, so a video can seek without downloading all of it.

## How the pieces fit
```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant P as Postgres (jobs, chunks)
  participant W as Worker
  participant D as Docling / Whisper
  participant L as Gemini
  Note over B,W: Ingest (non-blocking)
  B->>A: POST /documents (PDF or MP4)
  A->>A: save file under its sha256, sniff type
  A->>P: INSERT document + job (one transaction)
  A-->>B: 202 queued
  W->>P: claim job (SKIP LOCKED)
  alt PDF
    W->>D: layout, tables, bboxes
    W->>L: describe figures, read scanned pages
  else Video
    W->>D: faster-whisper, sentence timestamps
  end
  W->>P: chunks (kind, bbox, start_s, segments) + vectors
  B->>A: poll GET /documents/{id}
  Note over B,L: Ask
  B->>A: POST /ask
  A->>P: top-k chunks
  A->>L: grounded prompt ([mm:ss] sentence lines)
  A-->>B: SSE tokens, sources, done (cited pages / times)
  B->>B: badge click: draw bbox or seek video
```

## Decisions made this phase
- ADR 0021: job queue as a Postgres table with `SKIP LOCKED`, worker = same image with another command (over Redis + Celery/Arq).
- ADR 0022: Docling for layout, tables, OCR and bboxes; pypdf stays as fallback and as the P1 baseline.
- ADR 0023: Gemini Flash vision via `LLMProvider` for figures and scanned pages.
- ADR 0024: faster-whisper `small`, local (addendum: PyAV for decoding, pinned `av<19`).
- ADR 0025: react-pdf with a bbox overlay.
- ADR 0026: Tailwind CSS v4 utility classes, no component library.

## Gotchas and bugs we hit
- **`[00:00]` for every video citation.** A chunk kept only its start time, so every claim from a 30 s window cited the window start. Fix: migration 0004 `chunks.segments` (one `{s,e,t}` per sentence), the prompt shows `[mm:ss] sentence` lines, plus `POST /documents/{id}/reprocess` for videos ingested before the migration. After the fix the real model cited 00:02 / 00:14 / 00:26 on `meeting.mp4` (topics start at 0 / 14.2 / 26.7 s). That is one hand-checked video, not a benchmark.
- **Models write citation lists.** Gemini wrote `[00:25, 00:45]`; the first parser read one time and the citation silently vanished. Both the prompt builder and the UI parser now accept `, ; & - and`, and the prompt asks for one time per bracket. Lesson: only real model output finds this; unit tests with a fake LLM cannot.
- **PyAV 19 broke faster-whisper 1.2.1** (`metadata_errors` argument removed), so every video failed with a `TypeError`. Pinned `av<19`, with a real-decoder test that fails if the pin is lifted wrongly.
- **nginx cached the API's IP.** After a rebuild gave the API a new address, nginx kept calling the old one. Fixed with `resolver 127.0.0.11 valid=10s` and the upstream in a variable.
- **pdf.js worker blocked by MIME type.** nginx served `.mjs` as `application/octet-stream`, so the viewer never rendered. Added the `.mjs` type.
- **A PDF box drawn 32 px off after a refactor**, caught only because a headless-Chrome script compares the drawn box to the API's stored fractions. The UI has no committed test suite yet (see "Later" in PROGRESS).
- **Known loss:** the P1 "empty pages" count in the upload response is gone (it is in the worker log only).
- **Retry cost:** a job that fails on a vision quota error re-runs Docling and the vision calls that already succeeded.

## Measured results
| Metric | Before | After | How measured |
|---|---|---|---|
| Manual QA of P2 behaviour (table citation highlights the right box, video citation jumps to the right second) | n/a | works, per the project owner (2026-12-20) | Checked by hand in the web UI. **Not produced by an eval harness, so not a resume number.** |
| Docling time per page | n/a | about 4.9 s/page warm | One 1-page synthetic PDF on a CPU-only laptop. **Not citable**: re-measure on a real multi-page PDF. |
| Whisper `small` int8 real-time factor | n/a | 0.20 (37 s clip in 7.4 s) | One synthetic 37 s clip, same laptop. **Not citable**: re-measure on a real 10+ minute meeting. |
| Table / scan / figure retrieval vs the P1 pypdf baseline | pypdf: tables flatten, scans invisible | not yet recorded | Needs the golden set (P3 step 1). |
| Citation accuracy (page, bbox, timestamp) | n/a | not yet recorded | Needs the golden set. |
| Video window size (15 / 30 / 60 s) on retrieval | n/a | not yet recorded | Needs the golden set. |

Step 8 (evals) was verified by hand; the harness numbers are deferred to P3, whose first task is the golden eval set. Until then nothing in this table may go on a resume.

## Interview questions
1. Q: Why a Postgres table as the job queue instead of Redis plus Celery?
   A: At this scale one fewer service to run, and the job row is inserted in the same transaction as the document row, so a crash can never leave a document without a job (or the reverse). Workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`: the row is locked, other workers skip it instead of waiting, so no job runs twice. The trade-off is polling and no built-in retries or scheduling beyond what we wrote; at high throughput a broker is the better tool.
2. Q: How does a citation end up as a highlighted box on a PDF?
   A: Docling returns each block's bounding box, we store it on the chunk as page fractions, and `/ask` returns the sources with `kind` and `bbox`. The model only cites `[page N]`; the UI maps that badge to the best-ranked source on the page and draws the box with CSS percentages over the react-pdf page. Fractions make it zoom-independent. The weakness is ambiguity when two sources share a page.
3. Q: A video summary cited `[00:00]` for everything. What was wrong and how did you fix it?
   A: A chunk is a 30 s window and kept only its start, so all sentences in it shared one time. I kept per-sentence timestamps in a `segments` jsonb column, showed `[mm:ss] sentence` lines in the prompt, and let the model cite a sentence time. Retrieval still uses the window; citation uses the sentence. Videos ingested earlier had to be reprocessed.
4. Q: Why do tables and scans need different handling than normal text, and what does the VLM add?
   A: pypdf returns characters in reading order, so a table loses its column structure and a scan has no text layer. A layout model finds tables and keeps rows and columns (as markdown); a VLM reads figures and scanned pages and returns text we can embed. The cost is quota and latency, so we cap VLM calls per document, and the benefit is unmeasured until the golden set exists.
5. Q: Your unit tests pass with a fake LLM. Why did a citation bug still reach the real model?
   A: Fakes return the format you expect. Gemini wrote `[00:25, 00:45]` in one bracket and the parser dropped it. That is the difference between tests (does the code do what I wrote) and evals (is the real system good). The fix was a tolerant parser plus a prompt rule, and citation-format checks belong in the eval set.

## Resume bullet
None yet: no P2 number was produced by the harness. Draft to fill after P3 step 1 measures it: "Multimodal ingestion (Docling layout parsing, VLM figure descriptions, Whisper) with bounding-box and timestamp citations; table-question hit@5 improved from X to Y over a text-only baseline" (X and Y must come from `evals/`).
