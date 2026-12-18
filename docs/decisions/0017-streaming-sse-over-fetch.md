# 0017: Answer streaming: Server-Sent Events over fetch

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
LLM answers take seconds. Showing tokens as they arrive makes the app feel fast, and time-to-first-token is the latency number users notice.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| SSE over `fetch` | One-way stream of `event:`/`data:` frames over a normal HTTP response | Plain HTTP; works with `POST`; standard for LLM chat APIs; no extra libraries | One direction only; nginx buffering must be disabled for the route | Light | High |
| WebSocket | Persistent two-way connection | Two-way; needed for voice in P8 | More than needed; needs upgrade config and reconnect logic | Light | High |

## Decision
We chose **SSE over `fetch`** (the browser's `EventSource` only supports GET, so we read the response body stream ourselves). WebSockets are saved for P8.

## Consequences
- What gets easier: streaming through the existing nginx proxy with one config block; easy to test with `curl -N`.
- What gets harder / what we give up: we parse SSE frames ourselves in the web app; nginx needs `proxy_buffering off` and a long `proxy_read_timeout` on `/api/ask`.
- When we'd revisit this: P8, when voice needs two-way audio.

## What I learned
_To fill in, in your own words: why does a reverse proxy break streaming by default, and how do you fix it?_
