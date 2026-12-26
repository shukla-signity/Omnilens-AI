# 0009: Browser → API: same-origin `/api` proxy (Vite dev proxy + nginx)

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
The web page and the API run on different origins (ports). Browsers block cross-origin calls unless the API sends CORS headers or a proxy serves both under one origin. The P0 checkpoint also needs the web app running inside Docker Compose.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Same-origin `/api` proxy | Vite's dev proxy locally; in Compose, nginx serves the built app and forwards `/api/*` to the API | Browser sees one origin, so no CORS; mirrors real deployments (static files + reverse proxy) | One more component (nginx) and its config | Light (~50 MB image) | High |
| CORS in FastAPI + Vite dev server in a container | API allows the web origin via headers | Fewest new parts | Dev server in Compose, not production-style; CORS lists must track every origin | Light | Medium |
| FastAPI serves the built SPA | API image also hosts the static files | One container | Couples web and API releases; Python image needs a Node build | Light | Low–medium |

## Decision
We chose the **same-origin `/api` proxy**. The browser calls `/api/hello`; the proxy strips `/api` and forwards to the API's `/hello`. Locally that proxy is Vite's dev server, in Compose it is nginx.

## Consequences
- What gets easier: no CORS configuration; one URL for the whole app; production-like serving.
- What gets harder / what we give up: nginx config to maintain; proxies buffer responses by default, which must be turned off for streaming in P1.
- When we'd revisit this: if the web and API had to live on different domains (then CORS is required).

## What I learned
_To fill in, in your own words: what does the same-origin policy block, and how does a reverse proxy avoid CORS?_

## Update 2026-12-19: nginx kept a stale API address
nginx resolves a hard-coded `proxy_pass` name once at startup. After a rebuild the API container got a new IP and every `/api/*` call returned 502 until `web` was restarted. Fix in `apps/web/nginx.conf`: `resolver 127.0.0.11 valid=10s` (Docker's DNS) and `set $api_upstream api:8000;`, with `proxy_pass http://$api_upstream`. Because a variable `proxy_pass` does not strip the matched prefix, each location now does `rewrite ^/api/(.*)$ /$1 break;`. Verified by moving the API to a different IP while nginx kept running. Trade-off: a new DNS lookup at most every 10 s, and nginx starts even if `api` does not exist yet (it answers 502 until it does).
