# 0031: Topic segmentation for video parents

- **Date:** 2026-12-24
- **Phase:** P3
- **Status:** Accepted

## Context
Parents cut every 60 s land in the middle of an explanation about half the time. A meeting changes subject at a place we can detect: the sentences before and after talk about different things.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **A. TextTiling on sentence embeddings** | Compare the average meaning of a few sentences on each side of every gap; cut at deep similarity valleys | Local, uses the embedder we have, no new dependency, explainable | Needs size limits; boundaries blur by a few seconds | Local | High |
| B. LLM finds topic changes | Ask Gemini to list the sections | Understands content | Quota; long transcripts exceed one prompt; non-deterministic | Poor | Medium |
| C. Fixed 60 s groups | What step 1 did | Simple | Cuts mid-thought | Local | Low |
| D. Speaker or silence boundaries | Cut on a change of speaker or a long pause | Cheap | Needs diarization or audio timing we do not keep | Poor | Medium |

## Decision
We chose **A** (`ingest/topics.py`, pure functions). Every sentence is embedded; the similarity of the 5 sentences before and after each gap is turned into a depth score; valleys above mean + 0.5 std become cuts, but only between sentences (a Whisper segment that does not end in . ? ! is never a cut point, unless the whole transcript has no punctuation), no part shorter than 20 s, none longer than 90 s or 2,500 characters.

## Consequences
- What gets easier: parents follow the subject; the ingest log reports a `topics` time.
- What gets harder / what we give up: one more embedding pass (one vector per sentence); topic cuts are approximate (ground-truth checks below); parameters were set from the middle of a stable range on one video, not tuned.
- Measured (video "Give Me 25 Minutes..."; truth = the 17 lines that begin "Lesson N"; a cut counts if within 10 s): fixed 60 s cuts found 41% of topic starts by chance; topic cuts found 65% (59% before the sentence rule). Misses were off by 13-20 s, not absent. Retrieval metrics were unchanged from ADR 0030 (hit@1 0.894, MRR 0.934) while the text returned per source fell from 618 to 533 characters. One video and 17 points: treat as indicative.
- When we'd revisit this: with a second, differently structured meeting recording, and with the answer-correctness judge.

## What I learned
Averaging a window of sentences is what makes a similarity signal usable, because one short sentence has almost no meaning of its own; the price is that the cut position blurs. A defect I only saw by reading the actual cut points (parents starting mid-sentence) was invisible in every aggregate metric.
