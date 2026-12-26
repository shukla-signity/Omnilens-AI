# 0022: PDF layout parsing: Docling

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
P1 (pypdf) flattens tables (`Item Price Qty`), cannot read scanned pages, and only knows page numbers. P2 needs tables as structure, figure locations, OCR for scans and bounding boxes for citations.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Docling (IBM) | Layout + table models, OCR, bbox output | Local, free; bboxes and tables in one library | Heavy install; model download on first run; slow on CPU (seconds per page) | Free, CPU works | High |
| Unstructured | Multi-format partitioner | Many file types | Best features in the hosted paid API; weaker bboxes | Limited free tier | Medium |
| Marker | PDF to Markdown | Good Markdown | Weak bbox story; restrictive licence; wants a GPU | GPU preferred | Medium |

## Decision
We chose **Docling**. It is the only option giving layout, tables and bounding boxes locally and for free. Slow ingest is acceptable because ingestion now runs in the worker (ADR 0021). pypdf (ADR 0016) stays as a cheap fallback and as the P1 baseline for before/after evals.

## What we found when integrating it (2026-12-18)
- **CUDA trap:** `uv add docling` on Linux resolves PyPI's CUDA PyTorch: 127 packages, ~4 GB of `nvidia-*` libraries. We pin `torch`/`torchvision` to PyTorch's CPU index in `pyproject.toml` (`[tool.uv.sources]`); the `docling` dependency group totals ~1.6 GB and is installed only in the worker image.
- **OCR off:** Docling's default OCR engine (rapidocr) failed to load a model in our environment, and scans are the vision model's job (ADR 0023). `PdfPipelineOptions(do_ocr=False)`.
- **Coordinates:** Docling boxes are PDF points with a bottom-left origin. We store fractions of the page with a top-left origin (`bbox_to_fractions`, unit-tested).
- **Fonts:** the slim image has no system fonts; PDFs that do not embed Helvetica/Times were rendered wrongly and the layout model silently dropped a heading. The worker image installs `fonts-liberation`. Same code, same model weights and same package versions gave different output until fonts matched, so differences between environments can hide in the system layer.
- **Speed (CPU, 8 cores, 1-page PDF):** about 4.9 s warm. The first run in a fresh container took 99 s because it downloaded 506 MB of models into the `models` volume (`HF_HOME=/models/hf`).

## Consequences
- What gets easier: tables as markdown, headings kept with their paragraphs, bbox citations. Scanned pages are NOT solved here (OCR is off); they go to the vision model in P2 step 4.
- What gets harder / what we give up: a separate, much larger worker image (the Dockerfile has `api` and `worker` targets); a model cache volume; slower ingest (seconds per page); model weights are not pinned to a revision, so a new upstream model could change output. A Docling upgrade or a new base image needs the integration test (`uv run --group docling pytest tests/test_docling_integration.py`) re-run.
- When we'd revisit this: if CPU ingest time is unusable (measure it), or a free hosted parser appears.

## What I learned
_To fill in, in your own words: what does a layout model detect that text extraction cannot?_
