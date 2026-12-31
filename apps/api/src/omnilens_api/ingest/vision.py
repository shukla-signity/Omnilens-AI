"""Turn figure and scanned-page images into searchable text with a vision model (ADR 0023).

Why text and not image embeddings: our whole search stack (bge-small, HNSW, citations) works on
text. A description such as "bar chart of revenue by quarter, Q3 highest at 4.2M" is findable
by a question like "which quarter had the highest revenue?", and the user can read and judge
it. The price is that the model can be wrong, so these chunks keep their own `kind`
(figure / scan) and the UI can label them as machine-written.
"""

import asyncio
import logging
from dataclasses import dataclass, field, replace

from omnilens_api.ingest.layout import Block
from omnilens_api.llm.base import LLMProvider, RateLimited

log = logging.getLogger(__name__)

# A per-minute limit is worth waiting out here, with the batch still in memory. A longer one
# (the daily quota) is raised to the worker, which puts the job back in the queue.
RATE_LIMIT_TRIES = 3
MAX_WAIT_S = 60.0

FIGURE_PROMPT = (
    "This image is a figure cropped from a document. Describe it so that someone searching the "
    "document can find it. Say what kind of figure it is (chart, diagram, photo, ...), read out "
    "its title, axis labels, legend and the key numbers or trend, or the steps and labels of a "
    "diagram. Plain text, at most 120 words. Only state what is visible; do not guess."
)
SCAN_PROMPT = (
    "This image is one scanned page of a document. Transcribe all text on it in reading order. "
    "Write tables as markdown tables. Describe any figure in one sentence inside [square "
    "brackets]. Output only the page content, with no introduction. If a word is unreadable, "
    "write [unreadable]."
)


@dataclass(frozen=True)
class VisionStats:
    described: int = 0
    failed: int = 0
    skipped_no_llm: int = 0
    skipped_over_cap: int = 0
    last_error: str | None = field(default=None, compare=False)


async def _describe(llm: LLMProvider, image: bytes, prompt: str) -> str:
    for attempt in range(1, RATE_LIMIT_TRIES + 1):
        try:
            return (await llm.describe_image(image, prompt)).strip()
        except RateLimited as exc:
            wait = 15.0 * attempt if exc.retry_after is None else exc.retry_after
            if attempt == RATE_LIMIT_TRIES or wait > MAX_WAIT_S:
                raise
            log.info("vision call rate limited: waiting %.0f s", wait)
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")


async def describe_blocks(
    blocks: list[Block],
    llm: LLMProvider | None,
    max_calls: int,
    raise_if_all_fail: bool = True,
) -> tuple[list[Block], VisionStats]:
    """Fill in the text of every figure/scan block; return the blocks that now have text.

    - No LLM configured: image blocks are dropped (the document still ingests its text).
    - More image blocks than `max_calls`: the rest are dropped (free-tier quota guard).
    - One call failing is tolerated. If EVERY call fails the model is probably down or
      rate-limited, so raise: the job retries later instead of silently losing all figures.
      A caller that passes only part of a document sets `raise_if_all_fail=False` and decides
      itself, because one bad figure alone in its part says nothing about the model.
    """
    out: list[Block] = []
    described = failed = no_llm = over_cap = 0
    last_error: Exception | None = None

    for block in blocks:
        if block.image is None:
            out.append(block)
            continue
        if llm is None:
            no_llm += 1
            continue
        if described + failed >= max_calls:
            over_cap += 1
            continue
        prompt = SCAN_PROMPT if block.kind == "scan" else FIGURE_PROMPT
        try:
            text = await _describe(llm, block.image, prompt)
        except RateLimited:
            raise  # not this image's fault: dropping it would lose the figure for good
        except Exception as exc:  # one bad image must not sink the document
            failed += 1
            last_error = exc
            log.warning(
                "vision call failed page=%s kind=%s: %s", block.page_number, block.kind, exc
            )
            continue
        if text:
            described += 1
            out.append(replace(block, text=text, image=None))
        else:
            failed += 1

    if failed and not described and raise_if_all_fail:
        raise RuntimeError(f"vision model failed on all {failed} image(s): {last_error}")
    stats = VisionStats(
        described, failed, no_llm, over_cap, str(last_error) if last_error else None
    )
    if no_llm or over_cap or failed:
        log.warning("vision incomplete: %s", stats)
    return out, stats
