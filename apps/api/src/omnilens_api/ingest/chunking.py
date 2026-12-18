"""Split page text into overlapping chunks for embedding.

Rules (see the P1 concept primer):
- A chunk never crosses a page boundary, so each chunk has exactly one page to cite.
- Chunks are at most `max_chars` long; consecutive chunks of a page overlap by about
  `overlap` characters so a sentence cut at a boundary still appears whole in one chunk.
- Cuts prefer paragraph breaks, then sentence ends, then whitespace. Only a single
  token longer than the window (e.g. a long URL) is cut mid-word.

Sizes are in characters, not tokens, to stay simple and model-independent: ~1,000
characters is roughly 200-250 English words, well under bge-small's 512-token limit.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from omnilens_api.ingest.pdf import Page

DEFAULT_MAX_CHARS = 1000
DEFAULT_OVERLAP = 150

_SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s")


@dataclass(frozen=True)
class Chunk:
    page_number: int
    chunk_index: int  # position in the whole document, 0-based
    content: str


def _find_cut(text: str, start: int, end: int) -> int:
    """Pick where to end a chunk that would otherwise run to `end`.

    Looks only in the second half of the window, so a chunk is never tiny just because
    a paragraph break happens early. Returns `end` (a hard cut) if nothing fits.
    """
    floor = start + (end - start) // 2
    para = text.rfind("\n\n", floor, end)
    if para != -1:
        return para
    last_sentence = -1
    for m in _SENTENCE_END.finditer(text, floor, end):
        last_sentence = m.end()
    if last_sentence != -1:
        return last_sentence
    # Whitespace inside the window; +0 keeps the space out of this chunk's text.
    for i in range(end - 1, floor - 1, -1):
        if text[i].isspace():
            return i
    return end


def chunk_text(
    text: str, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP
) -> list[str]:
    """Split one page of text into overlapping chunks."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if not 0 <= overlap < max_chars // 2:
        # Overlap of half the window or more would make progress very slow or stall.
        raise ValueError("overlap must be >= 0 and less than half of max_chars")

    text = text.strip()
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            end = _find_cut(text, start, end)
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break

        # Step back by `overlap`, then move forward to the next word start so the next
        # chunk does not begin in the middle of a word.
        next_start = max(end - overlap, start + 1)
        while 0 < next_start < end and not text[next_start - 1].isspace():
            next_start += 1
        start = next_start if next_start > start else end
    return chunks


def chunk_pages(
    pages: Iterable[Page],
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """Chunk every page. Pages without text produce no chunks."""
    chunks: list[Chunk] = []
    for page in pages:
        for content in chunk_text(page.text, max_chars, overlap):
            chunks.append(Chunk(page.number, len(chunks), content))
    return chunks
