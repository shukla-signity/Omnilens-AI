"""Extract text from a PDF, one entry per page (ADR 0016).

Plain text extraction on purpose: tables, multi-column layouts and scanned pages
come out badly. Those failures are measured in the P1 evals and motivate P2.
"""

import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class PdfError(ValueError):
    """The upload is not a PDF we can read (corrupt, not a PDF, or encrypted)."""


@dataclass(frozen=True)
class Page:
    number: int  # 1-based, the number shown in [page N] citations
    text: str  # cleaned text; empty for pages with no extractable text (e.g. scans)


_HSPACE = re.compile(r"[ \t\f\v ]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_text(raw: str) -> str:
    """Normalise whitespace but keep paragraph breaks (blank lines).

    PDF extraction leaves odd spacing and runs of newlines. Chunking and embedding
    work better on tidy text, and the chunker uses blank lines as preferred split points.
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = (_HSPACE.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def extract_pages(data: bytes) -> list[Page]:
    """Return every page in order, including pages with empty text."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfError("PDF is encrypted")
        return [
            Page(number=i, text=clean_text(page.extract_text() or ""))
            for i, page in enumerate(reader.pages, start=1)
        ]
    except PdfError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as exc:
        # pypdf raises a variety of errors on damaged files; callers only need one.
        raise PdfError(f"could not read PDF: {exc}") from exc
