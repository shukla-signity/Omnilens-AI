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
from omnilens_api.ingest.safe_text import db_safe

log = logging.getLogger(__name__)

# (left, top, right, bottom) as fractions of the page, origin top-left, each 0..1.
# Fractions survive any zoom level: the viewer just multiplies by the rendered size.
BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Block:
    page_number: int  # 1-based
    # text/table: extracted by the parser. figure: a picture; scan: a whole page with no text
    # layer. The last two carry an `image` and get their `text` from the vision model.
    kind: Literal["text", "table", "figure", "scan"]
    text: str  # paragraph text, or the table as markdown; "" until the vision model fills it
    bbox: BBox | None  # None when the parser cannot say where it was
    image: bytes | None = None  # PNG bytes, only for figure/scan blocks awaiting a description
    # The section this block sits in, e.g. "7. Data warehouses › Slowly changing dimensions".
    # None when the parser cannot tell (pypdf) or before the first heading.
    heading: str | None = None
    # True for the heading line itself. It is NOT chunked: its words travel as the `heading`
    # prefix of every chunk under it, so they are not stored twice.
    is_heading: bool = False
    # Depth of a heading line (1 = top). Lets a batch of pages parsed on its own be placed under
    # the sections that were open before it (incremental.place_run). None = not known.
    heading_level: int | None = None

    def __post_init__(self) -> None:
        # Every parser and the vision model build Blocks, so this is the one place to clean.
        object.__setattr__(self, "text", db_safe(self.text))
        if self.heading is not None:
            object.__setattr__(self, "heading", db_safe(self.heading))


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


HEADING_SEP = " › "
MAX_HEADING_CHARS = 150  # a longer "heading" is a paragraph the layout model mislabelled


def update_headings(stack: list[str], text: str, level: int) -> list[str]:
    """The heading path after meeting a heading `text` of depth `level` (1 = top).

    A heading closes every section at its depth or deeper and opens a new one:
    [A, B] + C at level 2 -> [A, C]; + D at level 1 -> [D]. A jump (level 3 straight after
    level 1) just nests under what exists, so one badly levelled heading cannot drop a path.
    """
    level = max(level, 1)
    return [*stack[: level - 1], text]


def heading_path(stack: list[str]) -> str | None:
    return HEADING_SEP.join(stack) if stack else None


MIN_FIGURE_AREA = 0.03  # a picture must cover at least 3% of the page to be worth a call
FIGURE_PADDING = 0.04  # margin added around a figure's box, as a fraction of the page size


def _png(pil_image) -> bytes:
    buf = io.BytesIO()
    pil_image.save(buf, format="PNG")
    return buf.getvalue()


def render_region(data: bytes, page_number: int, bbox: BBox, pad: float, scale: float = 2.0):
    """PNG of one region of a page (fractions, top-left origin) plus `pad` of margin each side."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[page_number - 1].render(scale=scale).to_pil()
    finally:
        pdf.close()
    w, h = image.size
    left, top, right, bottom = bbox
    box = (
        int(max(left - pad, 0.0) * w),
        int(max(top - pad, 0.0) * h),
        int(min(right + pad, 1.0) * w),
        int(min(bottom + pad, 1.0) * h),
    )
    return _png(image.crop(box))


def render_pages(data: bytes, page_numbers: list[int], scale: float = 2.0):
    """Render whole PDF pages to PNG (pypdfium2 ships with Docling). scale 2 = 144 dpi."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        for n in page_numbers:
            page = pdf[n - 1]  # pypdfium2 pages are 0-based; ours are 1-based
            yield n, _png(page.render(scale=scale).to_pil())
    finally:
        pdf.close()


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
        from docling_core.types.doc import PictureItem, SectionHeaderItem, TableItem, TitleItem

        try:
            result = self._converter.convert(
                DocumentStream(name="doc.pdf", stream=io.BytesIO(data))
            )
        except ConversionError as exc:
            raise PdfError(f"Could not read this PDF: {exc}") from exc
        doc = result.document

        blocks: list[Block] = []
        headings: list[str] = []  # the current section path while we walk in reading order
        for item, _level in doc.iterate_items():
            if not item.prov:
                continue
            prov = item.prov[0]
            page = doc.pages[prov.page_no]
            box = prov.bbox
            bbox = bbox_to_fractions(
                box.l, box.t, box.r, box.b, box.coord_origin.name, page.size.width, page.size.height
            )
            if isinstance(item, SectionHeaderItem | TitleItem):
                title = (item.text or "").strip()
                if title and len(title) <= MAX_HEADING_CHARS:
                    level = 1 if isinstance(item, TitleItem) else item.level
                    headings = update_headings(headings, title, level)
                    blocks.append(
                        Block(
                            prov.page_no,
                            "text",
                            title,
                            bbox,
                            None,
                            heading_path(headings),
                            True,
                            level,
                        )
                    )
                    continue
            where = heading_path(headings)
            if isinstance(item, PictureItem):
                # Logos and icons are noise: only keep pictures big enough to carry content.
                area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
                if area >= MIN_FIGURE_AREA:
                    # Not Docling's own crop: its box was tight enough to cut a chart's title
                    # off (the model then described "values" with no idea they were revenue).
                    # Crop the rendered page with a margin around the box instead.
                    png = render_region(data, prov.page_no, bbox, FIGURE_PADDING)
                    blocks.append(Block(prov.page_no, "figure", "", bbox, png, where))
                continue
            if isinstance(item, TableItem):
                text = item.export_to_markdown(doc)
                kind = "table"
            else:
                text = getattr(item, "text", "") or ""
                kind = "text"
            if text.strip():
                blocks.append(Block(prov.page_no, kind, text.strip(), bbox, None, where))

        # A page with no text at all is a scan (or a picture of a page). Docling OCR is off,
        # so render the whole page and let the vision model read it; the figures on that page
        # are covered by the same transcription, so drop them to avoid describing twice.
        text_pages = {b.page_number for b in blocks if b.kind in ("text", "table")}
        scanned = [p for p in sorted(doc.pages) if p not in text_pages]
        if scanned:
            blocks = [b for b in blocks if b.page_number not in scanned]
            for page_no, png in render_pages(data, scanned):
                blocks.append(Block(page_no, "scan", "", None, png))
            blocks.sort(key=lambda b: b.page_number)  # stable: keeps reading order per page
        return ParsedPdf(len(doc.pages), blocks)
