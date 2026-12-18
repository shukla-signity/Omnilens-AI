# 0012: Web lint: oxlint

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
The web app needs a linter in CI and pre-commit. The official Vite React + TS template already configures oxlint (with React hooks rules) and the code passes it.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| oxlint | Rust JavaScript/TypeScript linter from the Oxc project | Already configured by the template; very fast; enforces the rules of hooks | Smaller rule/plugin ecosystem than ESLint | Best | Medium |
| ESLint | The long-standing JS linter | Largest rule ecosystem | Slower; more config; replaces the template's choice | Fine | Medium–high |

## Decision
We **keep oxlint**, as configured by the template; its React hooks rules are the ones that matter for a thin client.

## Consequences
- What gets easier: no extra setup; fast lint in CI.
- What gets harder / what we give up: some ESLint-only plugins are unavailable.
- When we'd revisit this: if we needed a rule only ESLint provides.

## What I learned
_To fill in, in your own words: what do the "rules of hooks" protect against in React?_
