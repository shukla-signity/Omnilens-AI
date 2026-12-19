# 0023: Figure understanding: Gemini Flash vision

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
Charts, diagrams and scanned pages carry meaning that text extraction drops. A vision-language model (VLM) can turn an image into searchable text.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Gemini Flash vision | Same model family and SDK as ADR 0015, with image input | No new key or SDK; behind our existing interface | Free-tier daily limits; images leave the machine | Free tier | High |
| Qwen-VL | Open VLM | Own the model | No dependable free endpoint; needs a GPU locally | Poor | Medium |

## Decision
We chose **Gemini Flash vision**, via a new `describe_image(image, prompt)` method on our `LLMProvider` interface. The worker retries with backoff on rate-limit errors (ADR 0021). Tests use a fake provider and never call the network.

## What we found when integrating it (2026-12-19)
- **Two inputs, one mechanism:** a *figure* (a picture on a page that has text) and a *scan* (a page with no text layer at all, so Docling's OCR-off parse finds nothing) both become image blocks; the vision model turns each into text. Figures on a scanned page are not described separately: the page transcription already covers them.
- **Measured live (gemini-3.5-flash-lite, one call each):** a synthetic scanned page with 3 lines was transcribed exactly (about 2.5 s); a bar chart's four values were all read correctly (about 1.9 s). Two examples, not an accuracy figure: a real evaluation comes in step 8.
- **Tight crop lost the title:** Docling's picture box cut off the chart's own title, and the description came back as "values across four quarters" with no mention of revenue. Cropping the rendered page with a 4% margin fixed it; the description now carries the title and units, and the question "what was the revenue in Q3" ranks the figure chunk first (distance 0.222).
- **Guards:** `MAX_VLM_CALLS` (default 20 per document) protects the free-tier quota; one failed image is skipped; if every call fails the job raises and retries with backoff instead of silently losing the figures; no API key means figures and scans are skipped and the text still ingests.

## Consequences
- What gets easier: no extra dependency; figures and scans become searchable text.
- What gets harder / what we give up: quota use per figure (capped per document); VLM output can be wrong or invented, so it keeps its own chunk kinds (`figure`, `scan`) and the UI should label it as machine-written; a retry after a quota error re-runs Docling and the calls that already succeeded (no per-image cache yet); image data is sent to Google.
- When we'd revisit this: when quota blocks eval runs, or P7 adds a local model.

## What I learned
_To fill in, in your own words: why describe a figure as text instead of embedding the image itself?_
