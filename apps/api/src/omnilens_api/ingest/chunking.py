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

from omnilens_api.ingest.layout import BBox, Block
from omnilens_api.ingest.pdf import Page

DEFAULT_MAX_CHARS = 1000
DEFAULT_OVERLAP = 150

_SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s")


@dataclass(frozen=True)
class Chunk:
    page_number: int
    chunk_index: int  # position in the whole document, 0-based
    content: str
    kind: str = "text"  # 'text' | 'table'
    bbox: BBox | None = None  # where on the page the content sits (fractions, top-left origin)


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


def _union(a: BBox | None, b: BBox | None) -> BBox | None:
    if a is None or b is None:
        return None  # one part has no position, so the whole group has no reliable one
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _compact_table(markdown: str) -> str:
    """Docling pads columns with spaces so they line up. That wastes characters (and embedding
    budget) and changes nothing for a reader or a model, so squeeze the padding out."""
    out = []
    for line in markdown.splitlines():
        line = re.sub(r" {2,}", " ", line)
        if set(line.replace("|", "").replace(" ", "")) <= {"-", ":"}:  # |---|---| separator row
            line = re.sub(r"-{2,}", "---", line)
        out.append(line)
    return "\n".join(out)


def _split_table(markdown: str, max_chars: int) -> list[str]:
    """A table longer than one chunk is split between rows. Every piece repeats the header
    (first two lines: column names and the separator) so a lone row is still readable."""
    lines = markdown.splitlines()
    if len(markdown) <= max_chars or len(lines) <= 3:
        return [markdown]
    header, rows = "\n".join(lines[:2]), lines[2:]
    pieces, current = [], header
    for row in rows:
        if len(current) + 1 + len(row) > max_chars and current != header:
            pieces.append(current)
            current = header
        current += "\n" + row
    pieces.append(current)
    return pieces


def chunk_blocks(
    blocks: Iterable[Block],
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """Turn layout blocks into chunks.

    - A chunk never crosses a page (one page to cite).
    - Figure and scan descriptions (from the vision model) are chunks of their own kind.
    - A table is its own chunk (split between rows if huge), never merged with prose.
    - Neighbouring paragraphs are grouped up to `max_chars`; a chunk's box is the union of
      its paragraphs' boxes. Paragraph boundaries are natural cuts, so no overlap is used
      between blocks; a single paragraph longer than `max_chars` is split with overlap and
      keeps the whole paragraph's box (a coarser highlight, but never a wrong page).
    """
    chunks: list[Chunk] = []
    group: list[Block] = []

    def emit(page: int, content: str, kind: str, bbox: BBox | None) -> None:
        chunks.append(Chunk(page, len(chunks), content, kind, bbox))

    def flush() -> None:
        if not group:
            return
        bbox: BBox | None = group[0].bbox
        for g in group[1:]:
            bbox = _union(bbox, g.bbox)
        emit(group[0].page_number, "\n\n".join(g.text for g in group), "text", bbox)
        group.clear()

    for block in blocks:
        if group and group[0].page_number != block.page_number:
            flush()
        if block.kind == "table":
            flush()
            for piece in _split_table(_compact_table(block.text), max_chars):
                emit(block.page_number, piece, "table", block.bbox)
        elif block.kind in ("figure", "scan"):
            # Machine-written text from the vision model. Its own chunk(s), never merged with
            # extracted prose, so the UI can label it and a wrong description stays contained.
            flush()
            for piece in chunk_text(block.text, max_chars, overlap):
                emit(block.page_number, piece, block.kind, block.bbox)
        elif len(block.text) > max_chars:
            flush()
            for piece in chunk_text(block.text, max_chars, overlap):
                emit(block.page_number, piece, "text", block.bbox)
        else:
            size = sum(len(g.text) + 2 for g in group) + len(block.text)
            if group and size > max_chars:
                flush()
            group.append(block)
    flush()
    return chunks
