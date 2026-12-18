# 0003: Python tooling: uv

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
Dependencies must resolve identically on the laptop, in Docker images and in CI, with a lockfile. AI phases will add heavy packages (embeddings, transformers), so install speed and caching affect every Docker build and CI run.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| uv | Package and project manager written in Rust | Very fast installs; lockfile; installs Python versions itself; fast Docker and CI caching | Newer tool, out since 2024 | Best | High: the modern standard |
| Poetry | Established dependency manager | Mature and widely documented | Slower; doesn't manage Python versions | Fine | Medium |
| pip + venv + pip-tools | The stdlib tools plus a lock step | Nothing new to learn | You write the glue yourself | Fine | Low |

## Decision
We chose **uv** because one tool covers Python version, virtualenv, dependencies and lockfile, and its speed keeps Docker builds and CI fast as AI dependencies grow.

## Consequences
- What gets easier: reproducible installs (`uv.lock`), `uv sync` in Docker/CI, pinning the Python version per project.
- What gets harder / what we give up: a newer tool with a faster-changing CLI; contributors need uv installed.
- When we'd revisit this: if uv hit a blocking bug with a required AI package.

## What I learned
_To fill in, in your own words: what does a lockfile guarantee, and why does uv's speed matter in CI?_
