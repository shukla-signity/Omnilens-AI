# 0004: CI: GitHub Actions

- **Date:** 2026-12-18
- **Phase:** P0
- **Status:** Accepted

## Context
Every PR should run lint and tests automatically before merge. The repo is already hosted on GitHub (`shukla-signity/Omnilens-AI`).

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| GitHub Actions | CI built into GitHub | Lives in the repo we already have; PR status checks; huge library of ready-made actions | Configuration is YAML-heavy | Free: unlimited minutes for public repos, 2,000 min/month for private | High |
| GitLab CI | GitLab's pipeline system | Strong pipelines | The repo is on GitHub, so it would need mirroring | Free tier | Medium |
| CircleCI | Hosted CI service | Fast, good caching | Another account and service to manage | Free tier, limited credits | Medium |

## Decision
We chose **GitHub Actions** because it is native to where the code and PRs already live, so CI results show directly on each PR at no cost.

## Consequences
- What gets easier: PR checks, branch protection tied to CI, secrets stored in the repo settings.
- What gets harder / what we give up: coupling to GitHub; YAML workflows can be hard to debug locally.
- When we'd revisit this: if the repo moved off GitHub or private-repo minutes ran out.

## What I learned
_To fill in, in your own words: what triggers a workflow, and what does a PR status check protect against?_
