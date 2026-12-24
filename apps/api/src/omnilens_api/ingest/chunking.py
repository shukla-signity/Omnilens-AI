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
from dataclasses import dataclass, replace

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
    # Index into the `parents` list of `chunk_hierarchical`; None = no parent (tables, figures,
    # scans, and chunks from the flat `chunk_blocks`).
    parent_ix: int | None = None


def with_heading(heading: str | None, body: str) -> str:
    """Put the section path above the text: "7. Data warehouses\\n\\n<chunk>".

    The chunk then carries its own context. A chunk that says "Type 2 adds a new row" now also
    says it is under "Slowly changing dimensions", both to the embedding model and to a keyword
    search (the stored text feeds both). Without a heading the text is unchanged.
    """
    return f"{heading}\n\n{body}" if heading else body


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

    - A chunk never crosses a page (one page to cite) or a section (one heading to name).
    - Heading lines are not chunked: their words become the prefix of every chunk under them.
    - Figure and scan descriptions (from the vision model) are chunks of their own kind.
    - A table is its own chunk (split between rows if huge), never merged with prose.
    - Neighbouring paragraphs are grouped up to `max_chars`; a chunk's box is the union of
      its paragraphs' boxes. Paragraph boundaries are natural cuts, so no overlap is used
      between blocks; a single paragraph longer than `max_chars` is split with overlap and
      keeps the whole paragraph's box (a coarser highlight, but never a wrong page).
    """
    chunks: list[Chunk] = []
    group: list[Block] = []

    def emit(block: Block, content: str, kind: str) -> None:
        chunks.append(
            Chunk(
                block.page_number,
                len(chunks),
                with_heading(block.heading, content),
                kind,
                block.bbox,
            )
        )

    def flush() -> None:
        if not group:
            return
        bbox: BBox | None = group[0].bbox
        for g in group[1:]:
            bbox = _union(bbox, g.bbox)
        merged = replace(group[0], bbox=bbox)
        emit(merged, "\n\n".join(g.text for g in group), "text")
        group.clear()

    for block in blocks:
        if block.is_heading:
            continue  # its words are already in `block.heading` of everything below it
        if group and (
            group[0].page_number != block.page_number or group[0].heading != block.heading
        ):
            flush()
        if block.kind == "table":
            flush()
            for piece in _split_table(_compact_table(block.text), max_chars):
                emit(block, piece, "table")
        elif block.kind in ("figure", "scan"):
            # Machine-written text from the vision model. Its own chunk(s), never merged with
            # extracted prose, so the UI can label it and a wrong description stays contained.
            flush()
            for piece in chunk_text(block.text, max_chars, overlap):
                emit(block, piece, block.kind)
        elif len(block.text) > max_chars:
            flush()
            for piece in chunk_text(block.text, max_chars, overlap):
                emit(block, piece, "text")
        else:
            size = sum(len(g.text) + 2 for g in group) + len(block.text)
            if group and size > max_chars:
                flush()
            group.append(block)
    flush()
    return chunks


# --- Parent-child chunking (small-to-big) -------------------------------------------------
#
# A CHILD is what search finds: ~500 characters, so its embedding is about one thing. A PARENT
# is what the LLM reads: the paragraphs around it, up to ~2,500 characters on the same page.
CHILD_MAX_CHARS = 500
CHILD_OVERLAP = 75
PARENT_MAX_CHARS = 2500


@dataclass(frozen=True)
class ParentSpec:
    page_number: int
    content: str


@dataclass(frozen=True)
class HierarchicalChunks:
    chunks: list[Chunk]  # the children (and parentless tables/figures/scans), in reading order
    parents: list[ParentSpec]


def chunk_hierarchical(
    blocks: Iterable[Block],
    child_max_chars: int = CHILD_MAX_CHARS,
    parent_max_chars: int = PARENT_MAX_CHARS,
    overlap: int = CHILD_OVERLAP,
) -> HierarchicalChunks:
    """Small chunks to search, bigger parents to read.

    Text blocks are first gathered into parents: consecutive paragraphs of ONE page, up to
    `parent_max_chars`. Each parent is then cut into children with the same rules as
    `chunk_blocks`. Parents are built from the original paragraphs, not from the children, so
    the overlap between children is never repeated inside a parent. A parent never crosses a
    page (a citation still has exactly one page) or a section heading (one topic per parent).

    Tables, figures and scans stay what they were: their own chunks with no parent. They also
    end the current parent, so reading order and chunk_index stay in step.
    """
    chunks: list[Chunk] = []
    parents: list[ParentSpec] = []
    group: list[Block] = []

    def flush() -> None:
        if not group:
            return
        parent_ix = len(parents)
        parents.append(
            ParentSpec(
                group[0].page_number,
                with_heading(group[0].heading, "\n\n".join(b.text for b in group)),
            )
        )
        for child in chunk_blocks(group, child_max_chars, overlap):
            chunks.append(replace(child, chunk_index=len(chunks), parent_ix=parent_ix))
        group.clear()

    for block in blocks:
        if block.is_heading:
            continue
        if block.kind != "text":
            flush()
            for child in chunk_blocks([block], child_max_chars, overlap):
                chunks.append(replace(child, chunk_index=len(chunks)))
            continue
        # A paragraph longer than a parent is cut first, so no parent exceeds the limit by much.
        pieces = (
            [block]
            if len(block.text) <= parent_max_chars
            else [replace(block, text=t) for t in chunk_text(block.text, parent_max_chars, overlap)]
        )
        for piece in pieces:
            size = sum(len(b.text) + 2 for b in group) + len(piece.text)
            if group and (
                group[0].page_number != piece.page_number
                or group[0].heading != piece.heading
                or size > parent_max_chars
            ):
                flush()
            group.append(piece)
    flush()
    return HierarchicalChunks(chunks, parents)
