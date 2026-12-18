# 0011: Python lint and format: Ruff

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
CI and pre-commit hooks need a Python linter (catch bugs and bad patterns) and a formatter (one consistent style, no style debates in review).

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Ruff | Linter + formatter in one Rust binary, by Astral (makers of uv) | Replaces flake8, isort, Black and more; very fast; one config in `pyproject.toml` | Newer | Best | High |
| flake8 + Black + isort | The long-established trio | Mature | Three tools, three configs; slow | Fine | Medium |

## Decision
We chose **Ruff** for both linting (`ruff check`) and formatting (`ruff format`).

## Consequences
- What gets easier: one tool and config; lint + format in well under a second.
- What gets harder / what we give up: nothing significant.
- When we'd revisit this: not expected.

## What I learned
_To fill in, in your own words: what is the difference between a linter and a formatter?_
