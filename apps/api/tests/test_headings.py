"""Heading-aware chunking: the section path travels with every chunk."""

from omnilens_api.ingest.chunking import chunk_blocks, chunk_hierarchical, with_heading
from omnilens_api.ingest.layout import HEADING_SEP, Block, heading_path, update_headings

BOX = (0.1, 0.1, 0.9, 0.2)


def head(page: int, text: str, path: str) -> Block:
    return Block(page, "text", text, BOX, heading=path, is_heading=True)


def body(page: int, text: str, path: str | None) -> Block:
    return Block(page, "text", text, BOX, heading=path)


# --- the heading stack (pure) --------------------------------------------------------------


def test_a_heading_closes_its_own_level_and_deeper_ones():
    stack = update_headings([], "A", 1)
    stack = update_headings(stack, "B", 2)
    assert stack == ["A", "B"]
    assert update_headings(stack, "C", 2) == ["A", "C"]  # sibling of B replaces it
    assert update_headings(stack, "D", 1) == ["D"]  # a new top-level section drops everything


def test_a_level_jump_nests_under_what_exists_instead_of_failing():
    assert update_headings(["A"], "X", 3) == ["A", "X"]
    assert update_headings([], "X", 3) == ["X"]
    assert update_headings(["A"], "X", 0) == ["X"]  # a nonsense level is treated as top level


def test_heading_path_is_none_before_the_first_heading():
    assert heading_path([]) is None
    assert heading_path(["A", "B"]) == f"A{HEADING_SEP}B"


# --- chunks carry their section ------------------------------------------------------------


def test_the_chunk_starts_with_its_section_path_and_the_heading_line_is_not_chunked():
    blocks = [
        head(1, "7. Data warehouses", "7. Data warehouses"),
        body(1, "A warehouse stores cleaned data.", "7. Data warehouses"),
    ]
    (chunk,) = chunk_blocks(blocks)
    assert chunk.content == "7. Data warehouses\n\nA warehouse stores cleaned data."
    assert chunk.content.count("7. Data warehouses") == 1  # not repeated as its own block


def test_text_without_any_heading_is_unchanged():
    (chunk,) = chunk_blocks([body(1, "Plain text.", None)])
    assert chunk.content == "Plain text."
    assert with_heading(None, "x") == "x"


def test_a_chunk_never_crosses_a_heading_even_when_both_sections_are_short():
    blocks = [body(1, "Refund text.", "Refunds"), body(1, "Shipping text.", "Shipping")]
    chunks = chunk_blocks(blocks)
    assert [c.content for c in chunks] == ["Refunds\n\nRefund text.", "Shipping\n\nShipping text."]


def test_paragraphs_of_one_section_are_still_grouped():
    blocks = [body(1, "First.", "Refunds"), body(1, "Second.", "Refunds")]
    (chunk,) = chunk_blocks(blocks)
    assert chunk.content == "Refunds\n\nFirst.\n\nSecond."


def test_a_table_gets_its_section_too_and_keeps_its_own_kind_and_box():
    table = Block(2, "table", "| a | b |\n|---|---|\n| 1 | 2 |", (0, 0.4, 1, 0.6), heading="Prices")
    (chunk,) = chunk_blocks([table])
    assert chunk.kind == "table" and chunk.bbox == (0, 0.4, 1, 0.6)
    assert chunk.content.startswith("Prices\n\n| a | b |")


def test_every_piece_of_a_long_paragraph_repeats_the_section():
    long = " ".join(f"w{i}" for i in range(400))
    chunks = chunk_blocks([body(1, long, "Big section")], max_chars=300, overlap=40)
    assert len(chunks) > 2 and all(c.content.startswith("Big section\n\n") for c in chunks)


# --- parents follow sections too -----------------------------------------------------------


def test_a_parent_never_crosses_a_heading_and_names_its_section_once():
    blocks = [body(1, "Alpha one.", "A"), body(1, "Alpha two.", "A"), body(1, "Beta one.", "B")]
    h = chunk_hierarchical(blocks, parent_max_chars=5000)
    assert [p.content for p in h.parents] == ["A\n\nAlpha one.\n\nAlpha two.", "B\n\nBeta one."]
    assert [c.parent_ix for c in h.chunks] == [0, 1]
    assert h.chunks[0].content.startswith("A\n\n")  # the child names its section as well
