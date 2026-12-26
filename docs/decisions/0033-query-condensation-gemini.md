# 0033: Query condensation with Gemini Flash via `LLMProvider`

- **Date:** 2026-12-24
- **Phase:** P3.5
- **Status:** Accepted

## Context
Retrieval embeds only the current question. A follow-up such as "and how does it compare to last year?" has no subject, so its vector matches the wrong chunks. Before searching, follow-ups must be rewritten into standalone questions using the recent history.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Gemini Flash via `LLMProvider` | Same provider, short rewrite prompt | No new dependency or key | Shares the rate limit with answers | Good | Medium |
| Groq small Llama | Second provider behind `LLMProvider` | Very fast; spreads rate limits | New SDK, key, provider to maintain | Good, more setup | High |
| Rule-based | Prepend the previous question | Free and instant | Fails on real coreference | Perfect | Low (kept as an eval baseline) |

## Decision
We chose **Gemini Flash through the existing `LLMProvider`**. It is skipped on the first turn of a chat. The rule-based rewrite is kept as an eval baseline. Every message stores its `condensed_query` so drift can be inspected.

## Consequences
- Easier: no new infrastructure; `FakeLLM` covers it in tests.
- Harder: one extra LLM round trip before retrieval on every follow-up (adds time to first token); two calls per follow-up against the free-tier quota.
- Revisit in P4 (model fallback/routing): moving the condenser to a faster provider is an `LLMProvider` swap.

## What I learned
(Owner to write after step 4.)
