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
