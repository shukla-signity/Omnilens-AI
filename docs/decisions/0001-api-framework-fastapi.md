# 0001: API framework: FastAPI

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
OmniLens needs an HTTP API from P0 onward. From P1 it must stream LLM tokens to the browser and wait on slow external model APIs without blocking other requests, so async I/O and easy streaming matter more than built-in admin/ORM features.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| FastAPI | Async Python framework built on Pydantic types | Most AI library examples use it; easy streaming (SSE); generates OpenAPI docs automatically | You choose the ORM, auth and project structure yourself | Light | High: the default in AI job postings |
| Litestar | Async framework using msgspec | Faster serialization; more structure built in | Small community; few AI examples to learn from | Light | Low–medium |
| Django Ninja | FastAPI-style API on top of Django | Comes with admin, ORM and auth | Heavier; Django's async support is partial | Medium | Medium |

## Decision
We chose **FastAPI** because nearly every AI library example and tutorial uses it, so when an AI concept is the hard part, the framework never is. Async + streaming responses cover the P1+ needs.

## Consequences
- What gets easier: streaming LLM output, request/response validation via Pydantic, auto-generated `/docs` for trying endpoints.
- What gets harder / what we give up: no built-in ORM, auth or admin; we pick and wire those ourselves (each via its own ADR).
- When we'd revisit this: if we needed a full admin back-office or raw serialization speed became a measured bottleneck.

## What I learned
_To fill in, in your own words: why FastAPI over Litestar or Django Ninja for an AI-heavy backend?_
