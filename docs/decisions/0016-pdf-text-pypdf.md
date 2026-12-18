# 0016: PDF text extraction: pypdf

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
P1 needs text from each page of an uploaded PDF, with the page number kept so answers can cite `[page N]`.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| pypdf | Pure-Python PDF library (BSD) | No native dependencies; simple per-page text; easy to explain | Weak on tables and multi-column layouts; no coordinates | Light | Medium |
| PyMuPDF | C-based library, AGPL | Faster; better layout; gives coordinates for highlighting | AGPL license; would hide the problems P2 is meant to solve | Light | Medium-high |
| pdfplumber | Built on pdfminer, good at tables | Table and character-position access | Slower; overlaps with P2's document intelligence | Light | Medium |

## Decision
We chose **pypdf**. P1 is deliberately plain: its extraction failures on tables and layouts become the measured motivation for P2.

## Consequences
- What gets easier: no native build steps in Docker or CI.
- What gets harder / what we give up: poor text from scanned PDFs (no OCR), tables and multi-column pages. These are expected and get logged.
- When we'd revisit this: in P2, where layout-aware parsing and a vision model replace it for hard documents.

## What I learned
_To fill in, in your own words: what kinds of PDFs does plain text extraction fail on, and why?_
