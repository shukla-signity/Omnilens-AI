# 0029: Parent-child (small-to-big) chunking

- **Date:** 2026-12-24
- **Phase:** P3
- **Status:** Accepted

## Context
One chunk had two jobs that pull apart. To be *found*, it should be small and about one thing. To be *answered from*, the LLM needs the text around it. The first golden-set run (`evals/p3/results/baseline-*.json`) showed the cost: question v24 ("what happened when the app team renamed the amount column?") has its answer at 1277-1294 s, but the 30 s window that ranked first held only 33% of it.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **A. Parent-child** | Search small children; give the LLM each child's stored parent | Precise matching and full context; parents and children can follow different rules | New table, a swap step, two sizes to tune | Local, no new dependency | High |
| B. Neighbour expansion | At query time add the chunks before and after each hit | No schema change; handles any boundary | Adds a fixed amount of text whether needed or not; duplicates when hits are adjacent | Local | Medium |
| C. Bigger flat chunks | Make every chunk 60 s / 2,000 characters | Nothing new | Embedding blurs several topics; worse ranking | Local | Low |

## Decision
We chose **A**. Table `parents` (migration 0006) holds the text the LLM reads; `chunks.parent_id` links each searchable child to it. Video: parents are non-overlapping groups of sentences (topic-based, ADR 0031), children are ~12 s windows inside one parent. PDF: a parent is consecutive paragraphs of one page and one section (up to 2,500 characters), children are ~500 characters. Tables, figures and scans have no parent. `retrieve(..., expand=True)` swaps each hit for its parent after ranking, keeps the best-ranked child's id, distance, bbox and rerank score, and merges two children of one parent into one source. `/search` and `/ask` take `expand=false` to see the children.

## Consequences
- What gets easier: an answer that crosses a child boundary is still whole inside the parent; the reranker scores short children, so a search was faster in our run (about 750 ms against 1,200 ms median, not a controlled timing); every parent sentence keeps its own time for citations.
- What gets harder / what we give up: a parent boundary can still cut an answer (on the 33 video questions the answer lies fully inside one returned source in 19, 58%, against 18, 55%, before); fewer, larger sources per question (4.2 on average); ingest writes two tables; documents ingested before 0006 keep working but need `POST /documents/{id}/reprocess` to get parents.
- Measured (47 answerable questions, rerank mode, 8 documents, one run each; `evals/p3/results/`): context hit@5 stayed 1.000, hit@1 0.915 -> 0.851 with parents alone (0.894 after ADR 0030, ADR 0031 left it there). 1 question = 2.1 points, so these are small differences. hit@5 was already 1.000 before any change, so this set cannot show an improvement in finding the answer; the answer-quality judge is still to be built.
- When we'd revisit this: after the answer-correctness judge exists, compare parent sizes (30 / 60 / 90 s) on faithfulness, not only on retrieval.

## What I learned
Splitting "what you search" from "what you read" removes a trade-off instead of picking a compromise size. The cost is bookkeeping, and the honest test is whether the LLM answers better, which retrieval metrics alone cannot show.
