# OmniLens AI: Learning-First Build Design

**Date:** 2026-12-17
**Status:** Approved

## Intent and why
OmniLens AI is one cohesive product covering seven AI domains: multimodal document/video intelligence, hybrid RAG + reranking, GraphRAG, multi-agent orchestration, fine-tuned SLMs, real-time voice, and LLMOps/evals. It is a resume project, but **learning is the main goal**. The user wants to understand each technology, why it was chosen over alternatives, and the Docker, infrastructure and GitHub workflow around it.

## Goals
- A working product that demonstrates all seven domains.
- The user can explain every technology choice and its trade-offs, which the ADRs and learning notes support.
- A professional repo: Docker Compose, CI, PRs, documentation.
- Resume claims backed by measured numbers.

## Non-goals
- Production scale, multi-tenant auth or paid infrastructure.
- Pre-deciding the tech stack. Choices are made phase by phase with the user.

## Anti-goals (failure even if it works)
- Code the user can't explain.
- Technologies added because they look good on a resume, without a problem they solve in this app.
- Unmeasured performance claims.

## Constraints
- User: strong developer (APIs, Docker, Postgres), new to AI.
- Free tiers + laptop: free LLM APIs, local Docker, Colab for fine-tuning; CPU-only laptop assumed.

## Approaches
| Approach | Trade-off | Outcome |
|---|---|---|
| **A. Thin working version first, then one domain per phase** | Always demoable; each tech solves a felt problem. Early parts get rewritten. | **Chosen** |
| B. Build each domain fully in sequence | Deep single pass per domain, but no product for weeks and choices made before the need is felt | Rejected |
| C. Separate mini-projects per domain | Easy to scope, but not one cohesive product | Rejected |

## Decided
- Phase order P0–P9 as in `docs/ROADMAP.md`. LLMOps (P4) was moved earlier than in the original brief so later phases are measurable (Claude's call, accepted with the plan).
- Working rules in `CLAUDE.md`: decision protocol with ADRs, teaching protocol, infra explanations, confirm-before-commit Git workflow, honesty rule for numbers.

## Left to the builder (decided per phase via the protocol)
- All concrete frameworks, libraries and services.
- Repo creation and the first commit (done as a taught step in P0).
