# 0013: Git hook runner: pre-commit

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
Lint/format problems and accidental secrets should be caught before a commit is created, not only later in CI. Git can run a script before each commit (a git hook); we need a tool to manage those scripts.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| pre-commit | Python-based hook framework, installed with `uv tool install` | Most widely used; official Ruff hook; ready-made checks for private keys, large files, YAML | Python-based (fine here) | Best | High |
| lefthook | Go-based hook manager | Fast; language-neutral | Fewer ready-made hooks | Fine | Medium |
| husky | Node-based hook manager | Standard in JS projects | Node-centred; awkward in a Python-first repo | Fine | Medium |

## Decision
We chose **pre-commit**. Its `detect-private-key` hook backs up the "no secrets in git" rule.

## Consequences
- What gets easier: the same checks run locally before commit and in CI (`pre-commit run --all-files`).
- What gets harder / what we give up: each clone must run `pre-commit install` once; hooks can be skipped with `--no-verify`, so CI remains the real gate.
- When we'd revisit this: not expected.

## What I learned
_To fill in, in your own words: why have both pre-commit hooks and CI if they run similar checks?_
