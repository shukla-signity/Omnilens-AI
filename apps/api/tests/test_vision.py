"""Vision step: image blocks become text; quota guard; partial and total failure."""

import asyncio

import pytest
from fakes import FakeLLM

from omnilens_api.ingest.chunking import chunk_blocks
from omnilens_api.ingest.layout import Block
from omnilens_api.ingest.vision import FIGURE_PROMPT, SCAN_PROMPT, describe_blocks

PNG = b"\x89PNG-fake"


def fig(page=1):
    return Block(page, "figure", "", (0.1, 0.1, 0.9, 0.5), PNG)


def scan(page=1):
    return Block(page, "scan", "", None, PNG)


def run(blocks, llm, cap=20):
    return asyncio.run(describe_blocks(blocks, llm, cap))


def test_figure_gets_its_description_and_loses_the_image():
    llm = FakeLLM()
    llm.image_replies = ["Bar chart: Q3 is highest at 4.2M."]
    (out,), stats = run([fig()], llm)
    assert (out.kind, out.text, out.image) == ("figure", "Bar chart: Q3 is highest at 4.2M.", None)
    assert out.bbox == (0.1, 0.1, 0.9, 0.5)
    assert stats.described == 1


def test_figures_and_scans_use_different_prompts():
    llm = FakeLLM()
    run([fig(), scan(2)], llm)
    assert [p for _, p in llm.image_calls] == [FIGURE_PROMPT, SCAN_PROMPT]


def test_text_and_table_blocks_pass_through_without_a_call():
    llm = FakeLLM()
    blocks = [Block(1, "text", "Hello", None), Block(1, "table", "| a |", None)]
    out, _ = run(blocks, llm)
    assert out == blocks and llm.image_calls == []


def test_without_a_vision_model_images_are_dropped_not_fatal():
    out, stats = run([Block(1, "text", "Hello", None), fig(), scan(2)], llm=None)
    assert [b.kind for b in out] == ["text"]
    assert stats.skipped_no_llm == 2


def test_the_per_document_cap_protects_the_quota():
    llm = FakeLLM()
    out, stats = run([fig(1), fig(2), fig(3), fig(4)], llm, cap=2)
    assert len(llm.image_calls) == 2 and len(out) == 2
    assert stats.skipped_over_cap == 2


def test_one_failed_image_is_skipped_the_rest_survive():
    llm = FakeLLM()
    llm.image_replies = [RuntimeError("429"), "Second figure."]
    out, stats = run([fig(1), fig(2)], llm)
    assert [b.text for b in out] == ["Second figure."]
    assert (stats.described, stats.failed) == (1, 1)


def test_every_call_failing_raises_so_the_job_retries_later():
    llm = FakeLLM()
    llm.image_replies = [RuntimeError("quota exhausted")] * 2
    with pytest.raises(RuntimeError, match="all 2 image"):
        run([fig(1), fig(2)], llm)


def test_an_empty_reply_counts_as_a_failure():
    llm = FakeLLM()
    llm.image_replies = ["   "]
    with pytest.raises(RuntimeError):
        run([fig()], llm)


def test_figure_and_scan_text_become_chunks_of_their_own_kind():
    blocks = [
        Block(1, "text", "Intro paragraph.", (0, 0, 1, 0.1)),
        Block(1, "figure", "A bar chart.", (0, 0.2, 1, 0.5)),
        Block(2, "scan", "Transcribed page text.", None),
    ]
    assert [(c.kind, c.page_number, c.content) for c in chunk_blocks(blocks)] == [
        ("text", 1, "Intro paragraph."),
        ("figure", 1, "A bar chart."),
        ("scan", 2, "Transcribed page text."),
    ]
