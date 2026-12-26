"""The REAL Docling parser on a real table. Slow (loads models), so it only runs where Docling
is installed:   uv run --group docling pytest tests/test_docling_integration.py
CI skips it (it does not install the docling group); the unit tests cover everything else."""

import pytest
from pdf_factory import make_table_pdf

pytest.importorskip("docling")

from omnilens_api.ingest.chunking import chunk_blocks  # noqa: E402
from omnilens_api.ingest.layout import DoclingParser  # noqa: E402


@pytest.fixture(scope="module")
def parsed():
    return DoclingParser.load().parse(make_table_pdf())


def test_table_is_found_as_markdown_with_columns_intact(parsed):
    (table,) = [b for b in parsed.blocks if b.kind == "table"]
    assert parsed.page_count == 1
    assert "| Item" in table.text and "Price" in table.text and "Qty" in table.text
    # The row keeps its cells together, the thing pypdf's flattened text loses.
    row = next(line for line in table.text.splitlines() if "Gadget" in line)
    assert "12.00" in row and "35" in row


def test_table_box_matches_where_it_was_drawn(parsed):
    (table,) = [b for b in parsed.blocks if b.kind == "table"]
    left, top, right, bottom = table.bbox
    # Drawn at x 72..432, y 640..544 of a 612x792 page, origin bottom-left.
    assert left == pytest.approx(72 / 612, abs=0.02)
    assert right == pytest.approx(432 / 612, abs=0.02)
    assert top == pytest.approx(1 - 640 / 792, abs=0.02)
    assert bottom == pytest.approx(1 - 544 / 792, abs=0.02)


def test_heading_and_paragraphs_are_all_found(parsed):
    # Regression: in a container with no fonts installed the heading silently disappeared.
    texts = [b.text for b in parsed.blocks if b.kind == "text"]
    assert "Quarterly Report" in texts
    assert any(t.startswith("Revenue grew") for t in texts)
    assert any(t.startswith("Shipping takes") for t in texts)


def test_chunks_separate_prose_from_the_table(parsed):
    chunks = chunk_blocks(parsed.blocks)
    kinds = [c.kind for c in chunks]
    assert kinds.count("table") == 1
    assert any("Shipping takes five business days" in c.content for c in chunks)
    assert all(c.bbox is not None for c in chunks)


def test_a_scanned_page_becomes_a_scan_block_with_an_image():
    from pdf_factory import make_scanned_pdf

    parsed = DoclingParser.load().parse(
        make_scanned_pdf(["Refund policy", "Items may be returned within 30 days."])
    )
    assert parsed.page_count == 1
    (block,) = parsed.blocks
    assert block.kind == "scan" and block.page_number == 1
    assert block.text == ""  # filled in later by the vision model
    assert block.image is not None and block.image.startswith(b"\x89PNG")


def test_the_text_pdf_has_no_scan_or_figure_blocks(parsed):
    assert {b.kind for b in parsed.blocks} == {"text", "table"}
    assert all(b.image is None for b in parsed.blocks)


def test_an_embedded_chart_becomes_a_figure_block_with_margin_around_it():
    import io

    from pdf_factory import make_figure_pdf
    from PIL import Image

    parsed = DoclingParser.load().parse(make_figure_pdf())
    (figure,) = [b for b in parsed.blocks if b.kind == "figure"]
    assert figure.image is not None and figure.image.startswith(b"\x89PNG")
    left, top, right, bottom = figure.bbox
    width, height = Image.open(io.BytesIO(figure.image)).size
    # The crop is the box PLUS a margin on every side, so it is larger than the box itself:
    # 2x render scale of a 612x792 pt page.
    assert width > (right - left) * 612 * 2 and height > (bottom - top) * 792 * 2
    assert {b.kind for b in parsed.blocks} == {"text", "figure"}
