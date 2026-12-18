# 0007: Test runner: pytest

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
The API needs automated tests that run locally and in CI, starting with the hello endpoints.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| pytest (+ httpx2, used by FastAPI's TestClient) | De-facto Python test framework | Fixtures, plain `assert`, huge plugin ecosystem; FastAPI's docs use it | One more dev dependency | Light | High |
| unittest | Standard-library xUnit-style framework | No dependency | Verbose class-based tests; weaker fixtures | Light | Low |

## Decision
We chose **pytest**, with FastAPI's `TestClient` to call the app in-process. The TestClient's HTTP library is **httpx2**: with `httpx`, Starlette 1.10 warns that httpx is deprecated for its test client and recommends httpx2 (switched 2026-12-18, before this ADR was committed).

## Consequences
- What gets easier: concise tests, shared fixtures (e.g. a DB connection) across tests.
- What gets harder / what we give up: nothing significant.
- When we'd revisit this: not expected.

## What I learned
_To fill in, in your own words: what is a pytest fixture, and what does TestClient save you from?_
