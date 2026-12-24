# evals

Evaluation and benchmark harness. Every number that goes on the resume (latency, cost, recall, accuracy) is measured here; see the honesty rule in `CLAUDE.md`.

Starts in P1 with a small golden question set.

## P3 retrieval eval (`evals/p3/`)
- `golden.jsonl`: 51 questions (47 answerable, 4 unanswerable) over the PDFs and videos in the local stack. **Drafted by Claude from the transcripts and chunk text, not yet reviewed by the owner.** Each question lists every place that answers it (PDF pages, video time ranges).
- `run_eval.py`: hit@1 / hit@k / MRR / context size / latency for `--mode dense|keyword|hybrid|rerank`; `--label x` saves `results/x.json`.
- `results/baseline-*.json`: the chunking as of P3 (30 s video windows, layout-aware PDF chunks), before any chunking change.
