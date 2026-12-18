# 0015: LLM: Gemini Flash behind our own interface

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
P1 needs an LLM to write an answer from retrieved chunks and stream it. Free tiers are small and change often (reports in Dec 2026: Gemini Flash roughly 20 to 500 requests/day depending on model; Groq about 100/day after a mid-December cut; unverified against the providers' own pages).

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Gemini Flash via `google-genai` | Google's official SDK, async streaming | Free tier; long context; good at following 'answer only from sources, cite pages' | Daily limits; model names change; data sent to Google | Free tier | High |
| Groq (gpt-oss-120b) | OpenAI-compatible API on fast hardware | Very fast tokens | Reportedly ~100 requests/day since Dec 14; Llama models no longer free | Free tier, small | Medium |
| Both, switchable | Two providers selected by env var | Compare and fall back when one hits its limit | More code and two keys now | Free | High |

## Decision
We chose **Gemini Flash** through the official `google-genai` SDK, behind our own small `LLMProvider.stream(prompt)` interface. The interface keeps the rest of the app provider-agnostic, so adding Groq later is one new class. The exact model name is read from `GEMINI_MODEL` and picked by listing the models the API key can use.

## Consequences
- What gets easier: swapping providers; testing with a `FakeLLM` so tests and CI never call the network or need a key.
- What gets harder / what we give up: free-tier quotas (we must keep eval runs small); a thin abstraction to maintain.
- When we'd revisit this: when the free tier stops being enough, or P7 adds a local small model as another provider.

## What I learned
_To fill in, in your own words: why put an interface between the app and the LLM SDK, and what do you give up by not using a gateway library like LiteLLM?_
