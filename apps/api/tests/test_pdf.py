import pytest
from pdf_factory import make_pdf

from omnilens_api.ingest.pdf import PdfError, clean_text, extract_pages


def test_extracts_one_entry_per_page_with_1_based_numbers():
    pages = extract_pages(make_pdf(["Refund policy: 30 days.", "Shipping takes 5 days."]))
    assert [p.number for p in pages] == [1, 2]
    assert "Refund policy" in pages[0].text
    assert "Shipping takes 5 days" in pages[1].text
    assert "Shipping" not in pages[0].text


def test_page_without_text_is_kept_but_empty():
    # Scanned pages look like this: present in the PDF, nothing extractable.
    pages = extract_pages(make_pdf(["Has text", "", "Also text"]))
    assert [p.number for p in pages] == [1, 2, 3]
    assert pages[1].text == ""


def test_parentheses_and_backslashes_survive():
    pages = extract_pages(make_pdf(["Total (net) = 5\\6"]))
    assert "Total (net) = 5\\6" in pages[0].text


@pytest.mark.parametrize("data", [b"", b"not a pdf at all", b"%PDF-1.4\ngarbage"])
def test_unreadable_input_raises_pdf_error(data):
    with pytest.raises(PdfError):
        extract_pages(data)


def test_clean_text_normalises_whitespace_but_keeps_paragraphs():
    raw = "Hello   world \t again\r\nline two\n\n\n\n\nnew   paragraph  \x00"
    assert clean_text(raw) == "Hello world again\nline two\n\nnew paragraph"
