import pytest

from omnilens_api.ingest.chunking import chunk_pages, chunk_text
from omnilens_api.ingest.pdf import Page

SENTENCE = "The quick brown fox jumps over the lazy dog. "


def long_text(n_sentences: int) -> str:
    return "".join(f"Sentence {i}: {SENTENCE}" for i in range(n_sentences)).strip()


def test_short_text_is_one_chunk():
    assert chunk_text("Just one short line.") == ["Just one short line."]


@pytest.mark.parametrize("text", ["", "   \n\n  "])
def test_empty_text_gives_no_chunks(text):
    assert chunk_text(text) == []


def test_no_chunk_exceeds_max_chars():
    chunks = chunk_text(long_text(80), max_chars=300, overlap=40)
    assert len(chunks) > 3
    assert all(0 < len(c) <= 300 for c in chunks)


def test_consecutive_chunks_overlap():
    text = long_text(80)
    chunks = chunk_text(text, max_chars=300, overlap=60)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        # The start of the next chunk must be found near the end of the previous one.
        head = nxt[:30]
        assert head in prev, f"no overlap: {head!r} not in {prev[-120:]!r}"
        assert prev.rfind(head) >= len(prev) - 60 - 40


def test_every_word_is_covered():
    text = long_text(60)
    chunks = chunk_text(text, max_chars=250, overlap=50)
    covered = " ".join(chunks)
    assert set(text.split()) <= set(covered.split())


def test_chunks_are_pieces_of_the_original_text():
    text = long_text(40)
    for c in chunk_text(text, max_chars=250, overlap=50):
        assert c in text


def test_prefers_sentence_boundaries():
    chunks = chunk_text(long_text(40), max_chars=300, overlap=40)
    # All but the last chunk should end where a sentence ends.
    assert all(c.endswith(".") for c in chunks[:-1])


def test_prefers_paragraph_breaks():
    para = "Alpha beta gamma delta. " * 12  # ~288 chars
    text = para.strip() + "\n\n" + para.strip()
    chunks = chunk_text(text, max_chars=400, overlap=40)
    assert chunks[0] == para.strip()


def test_word_longer_than_window_is_hard_cut_and_terminates():
    chunks = chunk_text("x" * 2500, max_chars=1000, overlap=100)
    assert all(len(c) <= 1000 for c in chunks)
    assert "".join(chunks).count("x") >= 2500  # nothing lost
    assert len(chunks) < 10  # and it made progress


def test_chunks_never_start_mid_word():
    chunks = chunk_text(long_text(60), max_chars=250, overlap=50)
    words = set(long_text(60).split())
    for c in chunks:
        assert c.split()[0] in words


@pytest.mark.parametrize(
    ("max_chars", "overlap"), [(0, 0), (-5, 0), (100, -1), (100, 50), (100, 99)]
)
def test_bad_parameters_are_rejected(max_chars, overlap):
    with pytest.raises(ValueError, match="must"):
        chunk_text("some text", max_chars=max_chars, overlap=overlap)


def test_chunks_never_cross_pages_and_index_is_global():
    pages = [
        Page(1, long_text(30)),
        Page(2, ""),  # no text: skipped
        Page(3, "Short final page."),
    ]
    chunks = chunk_pages(pages, max_chars=300, overlap=40)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert {c.page_number for c in chunks} == {1, 3}
    assert all(c.content in pages[0].text for c in chunks if c.page_number == 1)
    assert chunks[-1].page_number == 3
    assert chunks[-1].content == "Short final page."


def test_chunking_is_deterministic():
    text = long_text(50)
    assert chunk_text(text, 300, 50) == chunk_text(text, 300, 50)
