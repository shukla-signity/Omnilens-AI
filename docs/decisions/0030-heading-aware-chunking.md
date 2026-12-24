# 0030: Heading-aware chunking for PDFs

- **Date:** 2026-12-24
- **Phase:** P3
- **Status:** Accepted

## Context
A chunk like "Type 2 adds a new row with a start date" does not say what it is about. Docling (ADR 0022) already finds section headings, but `DoclingParser` treated them as ordinary paragraphs, so a heading could end one chunk while its text began the next.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **A. Section path as a prefix** | Track the heading path while parsing; never chunk across a heading; store `"Heading\n\ntext"` | No new service; the prefix feeds both the embedding and keyword search | Depends on Docling's heading levels | Local | High |
| B. LLM-written context per chunk ("contextual retrieval") | An LLM writes a sentence of context for every chunk | Works with no headings at all | One LLM call per chunk: heavy on the free tier | Poor | High |
| C. Do nothing | Keep chunks as they are | No risk | Chunks without context | n/a | None |

## Decision
We chose **A**. `Block` gained `heading` (the path, joined with ` › `) and `is_heading`. `DoclingParser` keeps a heading stack from `SectionHeaderItem`/`TitleItem` (a line over 150 characters is treated as a mislabelled paragraph). `chunk_blocks` and `chunk_hierarchical` drop heading lines, flush at every heading change, and put the path above each chunk and parent.

## Consequences
- What gets easier: a chunk names its own section to the embedding model, to keyword search and to the LLM; tables and figures get their section too.
- What gets harder / what we give up: Docling gave every heading in our 39-page guide the same level, so the path is the nearest heading only ("Slowly changing dimensions (SCD)"), never nested; chunks never merge across a heading, so short sections make short chunks (PDF parents average 380 characters against 335 for children, so small-to-big adds little on this document); every text chunk is a little longer.
- Measured (same setup as ADR 0029): context hit@1 0.851 -> 0.894 and MRR 0.918 -> 0.934, 2 questions out of 47: the direction is good, the size is within noise.
- When we'd revisit this: if nested headings are needed, derive the level from font size or numbering ("3.2") instead of Docling's level.

## What I learned
Retrieval can only match what a chunk says. Putting the section name inside the chunk is the cheapest way to give an isolated sentence its subject, and it costs nothing at query time.
