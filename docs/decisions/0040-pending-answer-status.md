# 0040: One answer at a time per chat, tracked by a message status

- **Date:** 2026-12-28
- **Phase:** P9 (hardening)
- **Status:** Accepted

## Context
The audit found two problems in `/ask`. Two questions sent at once in one chat were saved as
user, user, assistant, assistant, so memory paired answers with the wrong questions. An answer
that failed, or whose browser tab was closed, left no record at all.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Advisory lock for the whole stream | `pg_advisory_lock(chat)` until the answer ends | No schema change | Holds a DB connection per streaming answer, the pool exhaustion we are fixing | Poor | Low |
| In-process lock | A dict of `asyncio.Lock` in the API | Simple | Breaks with two API processes; lost on restart; still no record of failures | OK | Low |
| `status` column | The answer row is created `pending` with the question; a short row lock makes the claim atomic | No connection held; works across processes; failures are visible | A migration; an abandoned `pending` row needs a timeout | Good | High |

## Decision
We chose the **`status` column** (migration 0012): `pending`, `complete`, `partial`, `failed`.
A second question while one is pending gets 409. A pending row older than 5 minutes is treated
as abandoned. Only answered turns go into conversation memory and the summary.

## Consequences
- What gets easier: the UI can show why an answer is missing; partial text is kept.
- What gets harder / what we give up: every ending of the stream must settle the row. A response
  subclass does it, because a closed tab does not always close the generator.
- When we'd revisit this: if answers ever take longer than the 5-minute timeout (agents, P6).

## What I learned
A database lock costs a connection for as long as it is held. For something that lasts as long
as an LLM call, store the state in a row and lock only for the moment you change it.
