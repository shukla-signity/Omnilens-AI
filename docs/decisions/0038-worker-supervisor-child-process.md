# 0038: Load models on demand: a supervisor that starts a worker process per job type

- **Date:** 2026-12-27
- **Phase:** P9 (brought forward, before deployment)
- **Status:** Accepted

## Context
The worker loaded the embedder, Docling and Whisper at start and kept them until the container stopped, even if nobody uploaded anything. Measured on the test stack: about 1.1 GB idle before the first job, and 1.7-1.8 GB idle after a few small files, because memory used by a job was not given back. The API also loaded a reranker that only `mode=rerank` uses. No container had a memory limit.

We want RAM used only while there is work of that type, PDFs and recordings processed at the same time, and a file that is too big to hurt only itself.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Unload inside the worker | Drop the model object after some idle time | Smallest change | PyTorch, Docling and other libraries stay loaded; freed memory may stay with the process; an out-of-memory kill takes the whole worker down | OK | Medium |
| **Supervisor + child process, one container per job type** | A small process watches the queue and starts the heavy one, which exits when idle | Linux takes back everything on exit; a crash hits one job; each type has its own RAM limit | A cold start after idle; one more container | Good | High |
| One Docker container per job | The worker asks Docker for a container per file | Strongest isolation | Needs the Docker socket (as good as root on the laptop) or Kubernetes | Poor | High |

## Decision
We chose the **supervisor + child process**, as two Compose services from one image: `worker-pdf` (Docling) and `worker-media` (Whisper).

- `supervisor.py` imports no model library. It starts `worker.py` when a job of its kinds is waiting.
- `worker.py` claims a job, then loads the models, so a failed download is a normal failed attempt with an error the user can see. It keeps them while jobs keep coming and exits after `MODEL_IDLE_SECONDS` (300) without one.
- Two workers need reliable ownership. `jobs.locked_by` says who runs a job and a heartbeat renews the lease every 30 s; the lease is now 2 minutes instead of 3 hours. The old 3 hours was shorter than our longest real job (6.5 h), so a second worker would have run it twice.
- When a worker dies, the supervisor puts its job back at once. After the last attempt the document shows "ran out of memory" instead of staying on "processing".
- In the API, the reranker loads with the first `mode=rerank` question. The embedder stays loaded, since every normal search needs it.

## Consequences
- What gets easier: idle RAM is small; peak RAM has a hard limit; adding a file type means adding a worker.
- What gets harder / what we give up: the first upload after an idle period waits for the models to load; there are two processes per worker to understand; a job killed for memory is retried, which costs time before the user sees the error.
- When we'd revisit this: many users uploading all day (keep models loaded, add replicas), or a move to Kubernetes, where KEDA does the supervisor's work by scaling on queue length.

## What I learned
_To fill in, in your own words: why does ending a process free memory that deleting the model does not?_
