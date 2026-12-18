# 0024: Speech-to-text: faster-whisper (`small`, local)

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
Meeting videos must become timestamped text so answers can cite "jump to second X".

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| faster-whisper (local) | Whisper on CTranslate2 | Free, offline, segment timestamps, CPU-capable | About 1-2x realtime on CPU with `small`; model download | Free, CPU | High |
| Groq Whisper API | Hosted Whisper | Very fast | Rate limits and file-size cap; data leaves the machine | Free tier, limited | Medium |

## Decision
We chose **faster-whisper with the `small` model**. Slow transcription is fine in a background worker. Audio is extracted from MP4 with ffmpeg in the worker image. The model size comes from `.env`, so it can be changed.

## Consequences
- What gets easier: no quota, works offline, segment start/end times for citations.
- What gets harder / what we give up: long videos take minutes; ffmpeg and a model cache in the worker image.
- When we'd revisit this: if transcription time makes the demo unusable (measure it), then try the Groq API as a second provider.

## What I learned
_To fill in, in your own words: how do segment timestamps become a citation the player can seek to?_
