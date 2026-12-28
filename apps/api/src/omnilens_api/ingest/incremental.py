"""Page-level incremental ingest for new versions of a PDF (ADR 0036).

Measured on the live worker (one 3,853-page PDF): Docling parsing was 96% of ingest time,
embedding under 3%. So the saving is in NOT PARSING pages we have already parsed.

The idea is content-addressed caching (what build caches, rsync and git do): name each page
by a hash of what is on it. A page of the new version whose fingerprint matches a page of
the previous version is copied (chunks, parents, vectors, figure descriptions); only the
changed pages go to the parser. Everything here is a pure function, easy to test.
"""

import hashlib
import io
import re
from dataclasses import replace

from pypdf import PdfReader, PdfWriter

from omnilens_api.ingest.layout import HEADING_SEP, Block, heading_path, update_headings
from omnilens_api.ingest.pdf import PdfError


def _page_fingerprint(page) -> str:
    """sha256 of the page's whitespace-normalised text; for a page with no text (a scan),
    of its raw drawing instructions and image bytes instead.

    Text is the right key for most pages: re-exporting a document from Word changes the
    bytes of every page but not its words. The `t:`/`b:` prefix keeps the two kinds apart.
    """
    text = re.sub(r"\s+", " ", page.extract_text() or "").strip()
    h = hashlib.sha256()
    if text:
        h.update(b"t:" + text.encode())
        return h.hexdigest()
    h.update(b"b:")
    contents = page.get_contents()
    if contents is not None:
        h.update(contents.get_data())
    for image in page.images:
        h.update(image.data)
    return h.hexdigest()


def fingerprint_pages(data: bytes) -> list[str]:
    """One fingerprint per page, in page order. Blocking: call from a worker thread."""
    try:
        reader = PdfReader(io.BytesIO(data))
        return [_page_fingerprint(p) for p in reader.pages]
    except Exception as exc:  # pypdf raises many types for broken files
        raise PdfError(f"Could not read this PDF: {exc}") from exc


def match_pages(new: list[str], old: list[str]) -> list[int | None]:
    """For each new page (1-based order), the old page number with the same fingerprint, or
    None if it is new or changed. Matching is by content, not position, so a page inserted
    early only renumbers the pages after it instead of making them all look changed."""
    first: dict[str, int] = {}
    for number, fp in enumerate(old, start=1):
        first.setdefault(fp, number)
    return [first.get(fp) for fp in new]


def changed_runs(mapping: list[int | None]) -> list[list[int]]:
    """Consecutive changed pages grouped together: [[1, 2], [7]]. Each run is parsed as one
    sub-PDF, so the parser still sees neighbouring changed pages together."""
    runs: list[list[int]] = []
    for number, old in enumerate(mapping, start=1):
        if old is not None:
            continue
        if runs and runs[-1][-1] == number - 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return runs


def batches(runs: list[list[int]], size: int) -> list[list[int]]:
    """Runs cut into batches of at most `size` pages: the unit of parsing, saving and pausing."""
    return [run[i : i + size] for run in runs for i in range(0, len(run), size)]


def sub_pdf(data: bytes, pages: list[int]) -> bytes:
    """A new PDF holding only the given pages (1-based), in that order."""
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter()
    for number in pages:
        writer.add_page(reader.pages[number - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def place_run(blocks: list[Block], run: list[int], seed_heading: str | None) -> list[Block]:
    """Blocks parsed from a sub-PDF, moved back to their real page numbers.

    A run parsed on its own does not know the section it starts in: its blocks before the
    first heading come back with heading=None. `seed_heading` is the heading in force at the
    end of the page before the run, so those blocks get the section they really belong to.
    When the parser gives heading levels, the whole path is rebuilt from the seed: "2.1 Fees"
    found in this run then still sits under the "2. Pricing" of an earlier page.
    """
    placed = []
    path = seed_heading.split(HEADING_SEP) if seed_heading else []
    seen_heading = has_levels = False
    for b in blocks:
        if b.is_heading:
            seen_heading = True
            if b.heading_level is not None:
                has_levels = True
                path = update_headings(path, b.text, b.heading_level)
        if has_levels:
            heading = heading_path(path)
        else:
            heading = b.heading if (seen_heading or b.heading is not None) else seed_heading
        placed.append(replace(b, page_number=run[b.page_number - 1], heading=heading))
    return placed


def headings_after(
    blocks: list[Block], pages: list[int], start: str | None
) -> dict[int, str | None]:
    """The heading in force at the end of each of `pages` (ascending), given `start` before
    the first one. A page without blocks inherits the heading from the page before it."""
    last_on_page: dict[int, str | None] = {}
    for b in blocks:  # reading order: the last block of a page wins
        last_on_page[b.page_number] = b.heading
    out: dict[int, str | None] = {}
    current = start
    for number in pages:
        if number in last_on_page:
            current = last_on_page[number]
        out[number] = current
    return out
