# 0021: Background jobs: hand-rolled Postgres queue (`FOR UPDATE SKIP LOCKED`)

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
P1 ingestion is synchronous: the upload request waits for extract + embed + store. P2 adds Docling parsing, VLM calls and Whisper transcription, which take seconds to minutes. Uploads must return fast and the work must run in a separate worker, with retries.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Hand-rolled `jobs` table + `SKIP LOCKED` | ~100 lines on our SQLAlchemy + Alembic | No new service or dependency; enqueue is in the same transaction as the document row (no dual write); every mechanism visible | We write and test retries, backoff and stuck-job recovery | Free, no new container | High |
| Procrastinate | Postgres task-queue library | Retries, scheduling, CLI worker built in | Own schema migrations next to Alembic; hides the mechanism | Free | Medium-high |
| PGQueuer | Small async Postgres queue | Lightweight, async | Younger, less proven | Free | Medium |
| pgmq | Queue as a Postgres extension | Clean API | Not in the `pgvector/pgvector` image; needs a custom image | Image upkeep | Medium |
| Arq + Redis | Redis-backed async queue | Fast, simple | New Redis service; dual-write problem | Free | Medium |

## Decision
We chose a **hand-rolled `jobs` table claimed with `SELECT … FOR UPDATE SKIP LOCKED`**. Enqueue happens in the same transaction as the document insert. Failed jobs retry with backoff up to `max_attempts`; jobs stuck in `running` past a timeout return to `queued`. Re-ingesting a document deletes its old chunks first, so a retry is idempotent. The worker is the API image with a different command, as a new Compose service. Procrastinate is the fallback behind the same `enqueue()` function.

## Consequences
- What gets easier: no Redis; atomic enqueue; job status is a SQL query the UI can poll.
- What gets harder / what we give up: we own the retry and recovery logic; polling (about 1 s) instead of push; poor fit at high throughput.
- When we'd revisit this: if we need scheduling, many queues, or high throughput, move to Procrastinate or a broker.

## What I learned
_To fill in, in your own words: what does `SKIP LOCKED` do, and why does enqueueing in the same transaction avoid the dual-write problem?_
