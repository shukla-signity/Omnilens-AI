"""Parse a PDF into layout blocks: paragraphs and tables, each with a page and a bounding box.

Two parsers sit behind one small interface (ADR 0022):
- `PypdfParser`: the P1 baseline. One text block per page, no boxes, tables flatten.
- `DoclingParser`: a layout model finds headings, paragraphs and tables, and Docling gives
  each a box. Tables come out as markdown, so rows and columns survive.
Keeping the baseline lets the evals compare "before" and "after" on the same questions.
"""

import io
import logging
from dataclasses import dataclass
from typing import Literal, Protocol

from omnilens_api.ingest.pdf import PdfError, extract_pages

log = logging.getLogger(__name__)

# (left, top, right, bottom) as fractions of the page, origin top-left, each 0..1.
# Fractions survive any zoom level: the viewer just multiplies by the rendered size.
BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Block:
    page_number: int  # 1-based
    kind: Literal["text", "table"]
    text: str  # paragraph text, or the table as markdown
    bbox: BBox | None  # None when the parser cannot say where it was


@dataclass(frozen=True)
class ParsedPdf:
    page_count: int
    blocks: list[Block]


class PdfParser(Protocol):
    def parse(self, data: bytes) -> ParsedPdf:
        """Blocking and CPU-heavy: call from a worker thread. Raises PdfError if unreadable."""
        ...


def bbox_to_fractions(
    left: float,
    top: float,
    right: float,
    bottom: float,
    origin: str,
    page_width: float,
    page_height: float,
) -> BBox:
    """Convert a Docling box (PDF points) to page fractions with a top-left origin.

    PDF coordinates start at the BOTTOM-left, so there `top` > `bottom` and y grows upward.
    Screens start at the top-left and y grows downward, hence the `1 - y/height` flip.
    """

    def clamp(v: float) -> float:
        return min(max(v, 0.0), 1.0)

    if origin == "BOTTOMLEFT":
        t, b = 1 - top / page_height, 1 - bottom / page_height
    else:  # TOPLEFT
        t, b = top / page_height, bottom / page_height
    return (
        round(clamp(left / page_width), 4),
        round(clamp(min(t, b)), 4),
        round(clamp(right / page_width), 4),
        round(clamp(max(t, b)), 4),
    )


class PypdfParser:
    """P1 behaviour: plain text, one block per page."""

    def parse(self, data: bytes) -> ParsedPdf:
        pages = extract_pages(data)  # raises PdfError
        blocks = [Block(p.number, "text", p.text, None) for p in pages if p.text]
        return ParsedPdf(len(pages), blocks)


class DoclingParser:
    """Layout-aware parsing with Docling (heavy: needs the `docling` dependency group)."""

    def __init__(self, converter) -> None:
        self._converter = converter

    @classmethod
    def load(cls) -> "DoclingParser":
        # Imported here so the API image, which does not install Docling, never needs it.
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        # OCR off: pages without a text layer (scans) go to the vision model in P2 step 4.
        opts = PdfPipelineOptions(do_ocr=False)
        return cls(
            DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
            )
        )

    def parse(self, data: bytes) -> ParsedPdf:
        from docling.datamodel.base_models import DocumentStream
        from docling.exceptions import ConversionError
        from docling_core.types.doc import TableItem

        try:
            result = self._converter.convert(
                DocumentStream(name="doc.pdf", stream=io.BytesIO(data))
            )
        except ConversionError as exc:
            raise PdfError(f"Could not read this PDF: {exc}") from exc
        doc = result.document

        blocks: list[Block] = []
        for item, _level in doc.iterate_items():
            if not item.prov:
                continue
            prov = item.prov[0]
            page = doc.pages[prov.page_no]
            box = prov.bbox
            bbox = bbox_to_fractions(
                box.l, box.t, box.r, box.b, box.coord_origin.name, page.size.width, page.size.height
            )
            if isinstance(item, TableItem):
                text = item.export_to_markdown(doc)
                kind = "table"
            else:
                text = getattr(item, "text", "") or ""
                kind = "text"
            if text.strip():
                blocks.append(Block(prov.page_no, kind, text.strip(), bbox))
        return ParsedPdf(len(doc.pages), blocks)
