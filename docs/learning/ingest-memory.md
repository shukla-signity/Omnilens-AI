# Models on demand: using RAM only while there is work

## What we built
The worker used to load every model at start and keep it forever. Now each file type has its own worker, the models load when a file of that type arrives, and the RAM comes back when the work is over. Long PDFs are saved batch by batch, so a restart continues instead of starting again.

## Concepts (in my own words)
- **Model weights live in RAM.** A model is a big list of numbers. "Loading" copies it from disk to RAM. Downloading happens once; the RAM is paid for as long as the model is loaded.
- **Why the process must exit.** Deleting the model object frees its weights, but PyTorch, Docling and the rest stay loaded, and freed memory often stays with the process for reuse. When a process ends, Linux takes back all of it. That is why a small supervisor starts a separate worker process.
- **Cold start.** The price of unloading: the next file waits for the load. `MODEL_IDLE_SECONDS` (300) sets the balance.
- **Lease and heartbeat.** A worker "rents" a job for 2 minutes and renews the lease every 30 s. If it dies, the renewals stop and another worker takes the job. The time limit no longer depends on how long a job is.
- **Checkpoint.** Finished work saved so that a retry can skip it. It is only safe because a job can run twice with the same result (idempotent).
- **RAM that grows with the input.** Whisper's first step, the frequency analysis, takes the whole recording at once, so a longer recording needs more RAM. Cutting it into 10-minute pieces at quiet moments sets a ceiling on that step.
- **`mem_limit`.** The most RAM a container may use. Over it, the kernel kills a process with signal 9 (SIGKILL). The supervisor sees that, retries, and finally tells the user why.

## How the pieces fit
```mermaid
sequenceDiagram
  participant API
  participant Q as jobs table
  participant S as supervisor (about 56 MB)
  participant W as worker process
  API->>Q: INSERT job (ingest_pdf)
  S->>Q: is a job of my kind waiting?
  S->>W: start
  W->>Q: claim (locked_by = me)
  W->>W: load models
  loop every 20 pages
    W->>Q: save batch
    W-->>Q: heartbeat every 30 s
  end
  W->>Q: chunks + 'ready' in one transaction
  W->>W: no job for 5 minutes: exit
  Note over S,W: all of the worker's RAM is free again
```

## Decisions made
- ADR 0038: supervisor + child process per job type, over unloading inside the worker or one container per job.
- ADR 0039: one job with saved batches, over one long call or many small jobs.
- 4 threads per worker, measured below.
- Embedding batch size left alone: 256, 32 and 8 all peaked between 360 and 369 MB in a separate test.

## Gotchas and bugs we hit
- **The lease was shorter than the longest job.** 3 hours against 6.5. Harmless with one worker, a double run with two.
- **A dead job left its document on "processing" forever** when it had no attempts left. Job and document now change in one SQL statement.
- **A batch can start in the middle of a section.** "Refunds" must still become "Pricing › Refunds", so blocks now carry their heading level.
- **One bad figure alone in its batch looks like "every figure failed".** That rule is still decided for the whole document.
- **Laptops sleep.** Two test jobs ran through a 42-minute sleep and finished. Python's `perf_counter` does not count sleep, but log timestamps do.

## Measured results
Laptop: i5-8350U (4 cores, 8 threads), 15 GB RAM, no GPU. Tool: `evals/ram/measure.py`, on a separate Compose stack. RAM is the `anon` value of each container's cgroup, sampled 5 times a second. Raw rows: `evals/ram/results.jsonl`. The idle limit was 15 s for these runs.

| Metric | Before | After | Runs |
|---|---|---|---|
| Whole stack idle, fresh start (API, workers, database) | 1,474 MB | 413 MB | 1 / 1 |
| Workers idle, fresh start | 1,120 MB | 112 MB (2 x 56) | 1 / 1 |
| Workers idle after jobs | 1,582 to 2,073 MB | 112 MB | several |
| API idle | 344 MB | 286 MB | 1 / 1 |
| Worker peak, 25-minute video | 3,489 MB (it held 2,064 before the job) | 1,662 MB | 1 / 1 |
| PDF worker peak, 39 pages | 2,586 MB (shared worker, it held 1,767 before the job) | 2,054 MB | 1 / 1 |
| 39-page PDF + 25-minute video | 216 s + 512 s, one after the other | 600 s, both at once | 1 / 1 |

| Threads per worker | 64 s of audio | 5-page PDF |
|---|---|---|
| 4 | 22.7 s, 20.5 s | 77.7 s, 58.8 s |
| 8 | 31.1 s, 31.1 s | 57.8 s, 56.2 s |

**How far to trust this.** Most rows are single runs. The plan was three; the session ended before the "before" repeats ran. Repeat them before a number goes on a resume. The peak rows are not a fair one-to-one comparison: the old worker already held leftovers from earlier jobs. With both workers busy the total peak is about as high as before (3,697 against 3,855 MB); the gain is at rest, and in having a limit.

Also checked on the real stack: parsing 8 pages in batches of 3 gave the same 101 blocks as in one go; a worker killed after its first batch resumed and skipped it; with a 700 MB limit the PDF failed with "ran out of memory" and the supervisor kept running; the first `rerank` search took 1.2 s and the second 0.5 s.

## Interview questions
1. Q: Why start a process instead of just deleting the model?
   A: Deleting frees the weights at best. The libraries stay loaded and the allocator may keep the freed pages. Ending the process returns everything, and it also isolates crashes.
2. Q: How does a queue notice that a worker died?
   A: It can't see it directly. The worker renews a lease while it works; when the renewals stop for longer than the lease, the job goes back to the queue. Our supervisor is faster: it sees its child exit and returns the job at once.
3. Q: What if the "dead" worker was only frozen and comes back?
   A: Its next heartbeat finds that `locked_by` is no longer its own id, so it stops. Completing or failing the job checks the owner too, and ingestion is idempotent, so even a double run ends with one correct result.
4. Q: How do you keep RAM flat for inputs of any length?
   A: Process them in pieces and keep only the small result of each. Here: 20 pages, or 10 minutes of audio. The care goes into the borders: cut at a pause, carry the section path over.
5. Q: Why reset the attempt counter when a batch is saved?
   A: Attempts exist to stop jobs that get nowhere. A 6-hour job that is interrupted three times but moves forward each time should not be given up on.

## Resume bullet
Not yet: repeat the before/after runs three times first.
