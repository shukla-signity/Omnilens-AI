# 0022: PDF layout parsing: Docling

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
P1 (pypdf) flattens tables (`Item Price Qty`), cannot read scanned pages, and only knows page numbers. P2 needs tables as structure, figure locations, OCR for scans and bounding boxes for citations.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Docling (IBM) | Layout + table models, OCR, bbox output | Local, free; bboxes and tables in one library | Heavy install; model download on first run; slow on CPU (seconds per page) | Free, CPU works | High |
| Unstructured | Multi-format partitioner | Many file types | Best features in the hosted paid API; weaker bboxes | Limited free tier | Medium |
| Marker | PDF to Markdown | Good Markdown | Weak bbox story; restrictive licence; wants a GPU | GPU preferred | Medium |

## Decision
We chose **Docling**. It is the only option giving layout, tables and bounding boxes locally and for free. Slow ingest is acceptable because ingestion now runs in the worker (ADR 0021). pypdf (ADR 0016) stays as a cheap fallback and as the P1 baseline for before/after evals.

## Consequences
- What gets easier: tables as markdown, scanned pages, bbox citations.
- What gets harder / what we give up: larger worker image, model cache volume, slower ingest; Docling's bbox coordinate origin must be normalised once at ingest.
- When we'd revisit this: if CPU ingest time is unusable (measure it), or a free hosted parser appears.

## What I learned
_To fill in, in your own words: what does a layout model detect that text extraction cannot?_
