"""ADR 0036: the pure pieces of page-level reuse."""

import pytest
from pdf_factory import make_pdf

from omnilens_api.ingest.incremental import (
    changed_runs,
    fingerprint_pages,
    headings_after,
    match_pages,
    place_run,
    sub_pdf,
)
from omnilens_api.ingest.layout import Block
from omnilens_api.ingest.pdf import PdfError, extract_pages


def test_same_text_same_fingerprint_whatever_the_whitespace():
    a = fingerprint_pages(make_pdf(["Hello   world", "Page two"]))
    b = fingerprint_pages(make_pdf(["Hello world", "Page two"]))
    assert a[0] == b[0] and a[1] == b[1] and a[0] != a[1]


def test_blank_pages_get_a_fingerprint_too():
    fps = fingerprint_pages(make_pdf(["", "text"]))
    assert len(fps) == 2 and fps[0] != fps[1]


def test_unreadable_pdf_is_a_pdf_error():
    with pytest.raises(PdfError):
        fingerprint_pages(b"%PDF-1.7 garbage")


def test_match_by_content_survives_an_inserted_page():
    old = ["a", "b", "c"]
    new = ["a", "NEW", "b", "c", "d"]
    assert match_pages(new, old) == [1, None, 2, 3, None]


def test_duplicate_pages_map_to_the_first_old_copy():
    assert match_pages(["x", "x"], ["x", "x"]) == [1, 1]


def test_changed_pages_are_grouped_into_consecutive_runs():
    assert changed_runs([None, None, 3, None, 5, 6, None]) == [[1, 2], [4], [7]]
    assert changed_runs([1, 2]) == []
    assert changed_runs([None, None]) == [[1, 2]]


def test_sub_pdf_keeps_exactly_the_requested_pages_in_order():
    data = make_pdf(["one", "two", "three", "four"])
    pages = extract_pages(sub_pdf(data, [2, 4]))
    assert [p.text for p in pages] == ["two", "four"]


def B(page, text, heading=None, is_heading=False):
    return Block(page, "text", text, None, None, heading, is_heading)


def test_place_run_restores_page_numbers_and_seeds_the_opening_section():
    parsed = [
        B(1, "continues the section"),  # before any heading in the run: inherits the seed
        B(1, "Pricing", "Pricing", True),
        B(2, "prices", "Pricing"),
    ]
    placed = place_run(parsed, [7, 8], seed_heading="Setup")
    assert [(b.page_number, b.heading) for b in placed] == [
        (7, "Setup"),
        (7, "Pricing"),
        (8, "Pricing"),
    ]


def test_place_run_without_a_seed_leaves_headings_alone():
    placed = place_run([B(1, "x")], [3], seed_heading=None)
    assert placed[0].heading is None and placed[0].page_number == 3


def test_headings_after_carries_over_pages_without_blocks():
    blocks = [B(1, "a", "Intro"), B(3, "b", "Pricing")]
    assert headings_after(blocks, [1, 2, 3, 4], start=None) == {
        1: "Intro",
        2: "Intro",
        3: "Pricing",
        4: "Pricing",
    }
    assert headings_after([], [5], start="Setup") == {5: "Setup"}
