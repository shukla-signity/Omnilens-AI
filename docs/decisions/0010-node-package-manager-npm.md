# 0010: Node package manager: npm

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
The web app (ADR 0002) needs JavaScript dependencies installed reproducibly on the laptop, in Docker and in CI.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| npm | Package manager bundled with Node | Nothing extra to install; `package-lock.json` + `npm ci` for reproducible installs | Slower than pnpm | Best | Medium |
| pnpm | Fast, disk-efficient package manager | Speed; strict dependency resolution | Another tool; benefits show mostly in multi-package JS monorepos | Fine | Medium |

## Decision
We chose **npm**: one small frontend doesn't benefit enough from pnpm to justify another tool.

## Consequences
- What gets easier: zero setup; `npm ci` in Docker and CI.
- What gets harder / what we give up: slower installs.
- When we'd revisit this: if the repo grew several JavaScript packages.

## What I learned
_To fill in, in your own words: what is the difference between `npm install` and `npm ci`?_
