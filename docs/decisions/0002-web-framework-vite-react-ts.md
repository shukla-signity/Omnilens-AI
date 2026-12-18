# 0002: Web framework: Vite + React + TypeScript

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
We need a page that calls the API (P0 checkpoint), later growing into the chat, upload and voice UI. All AI logic lives in the Python API; the web app only needs to render and call it.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Next.js | React framework with server-side rendering and its own server layer | Biggest ecosystem; Vercel AI SDK chat components | Adds a second server layer next to FastAPI; complex server/client component model | Fine | High |
| Vite + React + TypeScript | Plain single-page app with a fast dev server | Simple; FastAPI holds all the logic; deploys free as a static site | No server-side rendering; you pick a router yourself | Best | Medium–high (React + TS) |
| SvelteKit | Compiled UI framework | Less code | Fewer ready-made AI and chat components | Fine | Lower |

## Decision
We chose **Vite + React + TypeScript** because the project's learning goal is AI on the backend; a thin single-page client avoids a second server layer to learn, and React + TS is still widely recognized.

## Consequences
- What gets easier: one source of truth for logic (FastAPI); free static hosting in P9.
- What gets harder / what we give up: no SSR/SEO; we choose a router and data-fetching approach ourselves; need CORS or a dev proxy between web and API.
- When we'd revisit this: if we needed SSR, SEO, or server-side secrets in the web tier.

## What I learned
_To fill in, in your own words: why a thin SPA instead of Next.js here?_
