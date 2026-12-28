# 0039: PDFs are parsed in batches of pages, and every finished batch is saved

- **Date:** 2026-12-27
- **Phase:** P9 (brought forward, before deployment)
- **Status:** Accepted

## Context
A PDF was parsed in one call and stored at the very end. Our 3,853-page PDF needed about 6.5 hours of parsing (ADR 0036), so any restart lost hours of work and repeated its vision calls. Every page image waited in RAM until parsing was over. A small PDF uploaded after a huge one waited for all of it.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Keep one job, one call | As before | Simple | All of the above | Poor for long files | Low |
| **One job, saved batches** | Parse N pages, save, continue; resume from the last saved batch | One job and one status per document; all chunks still appear together | Two more tables; headings must be carried across batches | Good | High |
| One job per batch (fan-out/fan-in) | Split into many jobs and a final "join" job | Batches can run on several workers | Coordination and partial failure to handle; one laptop has no spare workers | More than we need | High |

## Decision
We chose **one job with saved batches** of `PDF_BATCH_PAGES` (20).

- `ingest_runs` keeps the page fingerprints and the settings used; `ingest_slices` keeps each batch's blocks, with figures already described. Both are deleted when the document is ready. Progress made with other settings (parser, batch size, vision on or off) is not reused.
- Between batches the job steps aside if another PDF is waiting, or if the worker is shutting down. That is not a failed attempt.
- A saved batch resets the attempt counter: attempts are for jobs that get nowhere, not for long ones.
- Parsing gives each heading its level, so `place_run` can rebuild the full section path in a batch that starts in the middle of a section.
- `MAX_VLM_CALLS` still counts per document. "Every figure failed, so retry later" is still decided for the document as a whole.

## Consequences
- What gets easier: a crash costs at most one batch; vision quota is not spent twice; short files do not wait for long ones.
- What gets harder / what we give up: the PDF is cut into sub-PDFs, which costs some time per batch; two huge PDFs take turns.
- When we'd revisit this: several machines (then fan-out), or a parser that needs to see the whole document at once.

## What I learned
_To fill in, in your own words: what makes it safe to run the same job twice?_
