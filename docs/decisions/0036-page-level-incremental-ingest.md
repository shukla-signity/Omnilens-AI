# 0036: Page-level incremental ingest by fingerprint

- **Date:** 2026-12-24
- **Phase:** P3.5
- **Status:** Accepted

## Context
Measured on the live worker (one run, one laptop, `aws-general.pdf`, 3,853 pages, 7,055 chunks): Docling parsing 23,597 s (96.4%), embedding 647 s (2.6%), storing 13.5 s, vision 2.8 s. A new version re-parsed everything, so adding 10 pages cost about 6.5 hours. Reusing embeddings alone would save under 3%.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Embeddings only | Reuse vectors by chunk-text hash | Simple, always correct | Saves at most ~2.6% | Fine | Medium |
| Page-level reuse | Fingerprint pages (pypdf); Docling only changed pages; copy unchanged pages' chunks, parents, vectors, figure text; seed the heading | Saves about the unchanged share of the parse time | Reused pages keep their v1 heading if an earlier heading changed | Great | High |
| Unchanged prefix only | Reuse up to the first changed page | Always-correct context | An early edit re-parses everything | Good for appends | Medium |

## Decision
We chose **page-level reuse**. A page's fingerprint is the sha256 of its whitespace-normalised pypdf text, or of its raw content and image bytes when it has no text (scans). Pages are matched by fingerprint, not position, so inserted pages only renumber the rest. Changed pages are parsed in runs of consecutive pages (each run is cut out as a sub-PDF), and each run is seeded with the heading in force at the end of the page before it. Chunks and parents never cross a page (ADR 0029/0030), so a page's rows copy as a unit. Videos and audio are versioned but not reused.

## Consequences
- Easier: a new version costs roughly its changed pages; figure descriptions on unchanged pages are not re-requested (saves vision quota).
- Harder: a `pages` table (fingerprint, heading at the end of the page) for every PDF; documents ingested before this step have no fingerprints, so their first new version is parsed in full.
- Known staleness: a reused page whose inherited heading changed keeps the old heading.
- Revisit if headings get nested levels (then seed a stack, not one heading).

## What I learned
(Owner to write after step 7.)
