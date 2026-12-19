"""Layout blocks: bbox conversion and the block chunker (no Docling needed)."""

from pdf_factory import make_pdf

from omnilens_api.ingest.chunking import chunk_blocks
from omnilens_api.ingest.layout import Block, PypdfParser, bbox_to_fractions


def test_bottom_left_origin_is_flipped_to_top_left():
    # A box at the very top of a 792 pt page: PDF y runs 792 (top edge) down to 732.
    left, top, right, bottom = bbox_to_fractions(72, 792, 306, 732, "BOTTOMLEFT", 612, 792)
    assert (left, right) == (round(72 / 612, 4), 0.5)
    assert top == 0.0 and bottom == round(60 / 792, 4)  # starts at the top, 60 pt tall


def test_top_left_origin_is_only_scaled():
    assert bbox_to_fractions(61.2, 79.2, 306, 396, "TOPLEFT", 612, 792) == (0.1, 0.1, 0.5, 0.5)


def test_bbox_is_clamped_into_the_page():
    box_ = bbox_to_fractions(-5, 800, 700, -10, "BOTTOMLEFT", 612, 792)
    assert box_ == (0.0, 0.0, 1.0, 1.0)


def box(left, top, right, bottom):
    return (left, top, right, bottom)


def test_neighbouring_paragraphs_are_grouped_and_boxes_unioned():
    blocks = [
        Block(1, "text", "Heading", box(0.1, 0.1, 0.4, 0.15)),
        Block(1, "text", "A paragraph.", box(0.1, 0.2, 0.9, 0.3)),
    ]
    (chunk,) = chunk_blocks(blocks)
    assert chunk.content == "Heading\n\nA paragraph."
    assert chunk.bbox == box(0.1, 0.1, 0.9, 0.3)
    assert chunk.kind == "text"


def test_a_table_is_its_own_chunk_and_keeps_its_box():
    table = "| Item | Price |\n| --- | --- |\n| Widget | 4.50 |"
    blocks = [
        Block(1, "text", "Intro.", box(0.1, 0.1, 0.9, 0.2)),
        Block(1, "table", table, box(0.1, 0.3, 0.9, 0.5)),
        Block(1, "text", "Outro.", box(0.1, 0.6, 0.9, 0.7)),
    ]
    chunks = chunk_blocks(blocks)
    assert [(c.kind, c.content) for c in chunks] == [
        ("text", "Intro."),
        ("table", table),
        ("text", "Outro."),
    ]
    assert chunks[1].bbox == box(0.1, 0.3, 0.9, 0.5)
    assert [c.chunk_index for c in chunks] == [0, 1, 2]


def test_table_padding_is_squeezed():
    padded = "| Item   |   Price |\n|--------|---------|\n| Widget |    4.50 |"
    (chunk,) = chunk_blocks([Block(1, "table", padded, None)])
    assert chunk.content == "| Item | Price |\n|---|---|\n| Widget | 4.50 |"


def test_a_huge_table_splits_between_rows_and_repeats_the_header():
    rows = "\n".join(f"| item{i} | {i} |" for i in range(40))
    table = "| Name | Qty |\n| --- | --- |\n" + rows
    chunks = chunk_blocks([Block(1, "table", table, box(0, 0, 1, 1))], max_chars=200)
    assert len(chunks) > 1
    assert all(c.content.startswith("| Name | Qty |\n| --- | --- |") for c in chunks)
    assert all(len(c.content) <= 200 for c in chunks)
    body = "\n".join(c.content.split("\n", 2)[2] for c in chunks)
    assert body == rows  # no row lost or duplicated


def test_chunks_never_cross_pages():
    blocks = [Block(1, "text", "Page one.", None), Block(2, "text", "Page two.", None)]
    assert [(c.page_number, c.content) for c in chunk_blocks(blocks)] == [
        (1, "Page one."),
        (2, "Page two."),
    ]


def test_a_paragraph_longer_than_a_chunk_is_split_and_keeps_the_whole_box():
    long = "word " * 600
    chunks = chunk_blocks([Block(1, "text", long, box(0, 0, 1, 1))], max_chars=500, overlap=50)
    assert len(chunks) > 1
    assert all(c.bbox == box(0, 0, 1, 1) for c in chunks)


def test_a_group_with_an_unknown_position_has_no_box():
    blocks = [Block(1, "text", "a", box(0, 0, 1, 1)), Block(1, "text", "b", None)]
    assert chunk_blocks(blocks)[0].bbox is None


def test_pypdf_parser_gives_one_unpositioned_block_per_page_with_text():
    parsed = PypdfParser().parse(make_pdf(["First page.", "", "Third page."]))
    assert parsed.page_count == 3
    assert [(b.page_number, b.text, b.bbox) for b in parsed.blocks] == [
        (1, "First page.", None),
        (3, "Third page.", None),
    ]
