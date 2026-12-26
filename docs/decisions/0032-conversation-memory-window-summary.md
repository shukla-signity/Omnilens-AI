# 0032: Conversation memory: sliding window + rolling summary

- **Date:** 2026-12-24
- **Phase:** P3.5
- **Status:** Accepted

## Context
`/ask` is single-turn: the answer LLM never sees earlier turns, so "make it shorter" or "as you said above" can't work. Sending the whole history each turn makes tokens per turn grow without bound, and the total cost of a chat grows roughly quadratically with its length. Free-tier token limits make that a real limit, not a theoretical one.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Full history | Every turn sent every time | Simplest, nothing forgotten | Unbounded tokens | Poor for long chats | Low |
| Sliding window | Last N question/answer pairs only | Cheap, predictable, no extra call | Forgets older facts | Great | Medium |
| Window + rolling summary | Last N turns verbatim + an LLM summary of older turns, refreshed after each answer | Bounded tokens and long-range memory | One background LLM call per turn; summaries can drop details | Good (the call is off the critical path) | High |

## Decision
We chose **window + rolling summary**, N configurable (`MEMORY_WINDOW_TURNS`, default 4). The window is built first and the summary second, so the eval can show what the summary adds.

## Consequences
- Easier: tokens per turn stay roughly flat; old context survives as a summary.
- Harder: a second LLM call per turn (after the answer streams, so the user doesn't wait); the summary is lossy and can be wrong; it is stored on the conversation, so it must be refreshed consistently.
- Revisit if: the eval shows the summary hurts answers, or free-tier quota runs out (then window only).

## What I learned
(Owner to write after step 4.)
