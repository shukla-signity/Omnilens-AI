# 0008: ASGI server: Uvicorn

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
FastAPI is an ASGI application object; it does not listen on a port. To reach the API with curl, from the web app, or from a container, a server must accept TCP connections, parse HTTP, run the event loop and call the app through the ASGI interface. Later it must hold streaming responses open (P1) and serve WebSockets (P8).

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Uvicorn | The standard ASGI server used in FastAPI's docs | Most documented; `--reload` for development; streaming and WebSockets | Fewer process-manager features (not needed in one container) | Light | High |
| Granian | ASGI server written in Rust | Faster in benchmarks | Smaller community; speed irrelevant while LLM calls dominate latency | Light | Medium |
| Hypercorn | ASGI server with HTTP/2 and HTTP/3 | Newer protocols | Slower; HTTP/2 not needed | Light | Low |

## Decision
We chose **Uvicorn** (installed as `uvicorn[standard]`: uvloop event loop, httptools parser, websockets, and file watching for `--reload`). Request latency will be dominated by LLM calls taking seconds, so server speed is not the constraint.

## Consequences
- What gets easier: local dev with `--reload`; a one-line container start command; streaming and WebSockets later.
- What gets harder / what we give up: nothing significant at our scale.
- When we'd revisit this: if P4 measurements show server overhead matters, or we need HTTP/2.

## What I learned
_To fill in, in your own words: what is ASGI, and what does the server do that FastAPI doesn't?_
