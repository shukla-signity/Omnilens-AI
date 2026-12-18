# 0023: Figure understanding: Gemini Flash vision

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
Charts, diagrams and scanned pages carry meaning that text extraction drops. A vision-language model (VLM) can turn an image into searchable text.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Gemini Flash vision | Same model family and SDK as ADR 0015, with image input | No new key or SDK; behind our existing interface | Free-tier daily limits; images leave the machine | Free tier | High |
| Qwen-VL | Open VLM | Own the model | No dependable free endpoint; needs a GPU locally | Poor | Medium |

## Decision
We chose **Gemini Flash vision**, via a new `describe_image(image, prompt)` method on our `LLMProvider` interface. The worker retries with backoff on rate-limit errors (ADR 0021). Tests use a fake provider and never call the network.

## Consequences
- What gets easier: no extra dependency; figures and scans become searchable text.
- What gets harder / what we give up: quota use per figure (cap figures per document, record the count); VLM descriptions can be wrong, so they are labelled `kind=figure` in the UI.
- When we'd revisit this: when quota blocks eval runs, or P7 adds a local model.

## What I learned
_To fill in, in your own words: why describe a figure as text instead of embedding the image itself?_
