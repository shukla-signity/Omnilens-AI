# Hardening: audit fixes (2026-12-28)

Plan items A1-A5 and A11. Tests are in `apps/api/tests/test_hardening.py`.

## What broke and why
| Item | Cause | Fix |
|---|---|---|
| A1 connection held during the stream | FastAPI closes a `yield` dependency only after a streamed response ends | Close the connection before returning the stream |
| A2 two questions scramble a chat | Nothing stopped a second request | Row lock + `pending` answer row (ADR 0040) |
| A3 failed answers vanish | The answer was inserted only after success | The row exists from the start and records how it ended |
| A4 old and new versions both searched | "Everything" did not filter replaced versions | Leave a version out once its replacement is ready |
| A5 one odd character fails a PDF | Postgres refuses NUL and lone surrogates | Clean text where `Block` and `Segment` are built |
| A11 a document can forge sources | Filename and text were pasted into the prompt's tags | Escape them |

## Lessons
- A comment is not a fact: `ask.py` said the connection was released, and it was not.
- A concurrency test must force the overlap. The first version of the two-claims test passed
  with the lock removed, because the two calls simply ran one after the other.
- Escaping stops document text from *forging the prompt's structure*. It does not stop a model
  from obeying instructions written inside a source; that needs guardrails and evals (P4).

## Interview questions
1. **Why is streaming an LLM answer dangerous for a connection pool?** The request lasts as long
   as the model talks. Anything held for the request (a connection, a transaction, a lock) is
   held that long, so a handful of users can exhaust the pool.
2. **How do you stop two concurrent writes to one chat without holding a lock for a minute?**
   Lock the chat row briefly, check for a `pending` answer, insert one, commit. The state lives
   in the row, not in the lock.
3. **What happens when the client disconnects mid-stream?** The server cancels the response, and
   an async generator suspended at `yield` may never be closed. Settle state around the response
   itself, and shield that write from the cancellation.
4. **Is prompt injection solved by escaping?** No. Escaping protects delimiters. The instructions
   are still text the model reads; defences are layered and must be measured.
5. **Why is a database `DataError` not worth retrying?** The same input gives the same refusal,
   and here each retry re-ran minutes of PDF parsing.

## Infra batch (B1, B3, B6, B9)
| Problem | Fix | How it was checked |
|---|---|---|
| Any code edit reinstalled every dependency | Copy `pyproject.toml` + `uv.lock`, install, then copy the code | After a one-line edit the dependency layers were `CACHED` |
| Logs grew without limit; Postgres had defaults and no memory limit | 3 x 10 MB log files; `shared_buffers`, `maintenance_work_mem`, `shm_size`, `mem_limit` | `docker inspect` and `SHOW` |
| nginx: no compression, no security headers, `/ask` and uploads unlimited | gzip, CSP and friends, `limit_req` on POSTs only | curl; headless Chrome with the PDF viewer (no CSP violations) |
| Job queries without an index; finished jobs kept forever | Two partial indexes; delete `done` jobs after 7 days | Test + `pg_indexes` |

Main bundle on the test stack: 269 KB plain, 97 KB gzipped (one `curl` of one build).

Words worth knowing:
- **Layer cache:** each Dockerfile line makes a layer; a changed line rebuilds it and all after it.
- **`shm_size`:** size of `/dev/shm`, memory that processes share. Parallel index builds use it.
- **Content-Security-Policy:** a header telling the browser where code and data may come from, so
  an injected script from elsewhere does not run.
- **Partial index:** an index over only the rows matching a `WHERE`, so it stays tiny.

## Resilience batch (A6-A10, A12, B5; 2026-12-31)
Tests are in `apps/api/tests/test_resilience.py`.

| Failure | Fix |
|---|---|
| A new version stacked on one that was still processing | 409 until it is `ready`; unique index on `version_of` (migration 0014) |
| A worker that crashed at startup was restarted every 5 s and looked healthy | Pauses double up to 5 min; after 3 in a row the healthcheck fails |
| A hung worker was never noticed (stuck jobs were only checked between workers) | The supervisor watches the running worker's lease and kills it |
| A hung supervisor stayed "up" | A watchdog thread exits, so Docker restarts the container |
| A Gemini 429 dropped figures or used up the job's attempts | Short limits are waited out; long ones put the job back with a delay and no attempt used, up to 30 times |
| A long recording was decoded whole and started over after a restart | Decoded as a stream, each 10-minute piece saved |
| All vectors of a huge document held at once | Embed and insert 1,000 chunks at a time |
| Small things | Blank questions, PDF detection order, `nosniff`, internal errors shown to users, unknown job kinds, CPU work on the event loop, "no documents" when nothing matched |

Measured: decoding a 3-hour file (44.1 kHz stereo WAV of noise, decode and cut only, no model,
one run each, peak process RSS from `ru_maxrss`): **1,715 MB with faster-whisper's
`decode_audio`, 194 MB with the streaming decoder**; both give identical samples.
Not measured: the RAM saved by batched embedding (A10).

Left out: a citation is checked against page numbers, not which document, because the answer's
`[page N]` format does not name one. Changing the format belongs with the evals (P4).
A model call hung in a thread while the event loop still runs is not detected.

Words worth knowing:
- **HTTP 429 / backoff:** "too many requests"; wait, and wait longer each time it repeats.
- **Watchdog:** a separate thread or process that restarts something that stopped making progress.
- **Checkpoint:** saved partial progress, so a retry continues instead of starting again.

### Interview questions
1. **Should a rate-limited job count as a failed attempt?** No. Attempts guard against work that
   can never succeed; a quota is temporary. It needs its own, larger limit so it can't wait forever.
2. **Docker marks a container unhealthy. What happens next?** Under plain Compose, nothing: restart
   policies react to the process exiting. So a stuck process has to exit by itself.
3. **Why did the watchdog need a thread and not an async task?** If the event loop is stuck, no
   task on it runs, including the one meant to notice.
4. **How do you keep memory flat while processing a long file?** Process it as a stream: hold one
   piece, save its result, drop it.
5. **Why add a unique index when the code already checks?** Two requests can both pass a check
   before either writes; only the database sees both.
