"""PDF batches (ADR 0039): saved progress, resuming, pausing, and the same result as one go."""

import asyncio
import os

from fakes import FakeEmbedder, FakeLLM
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine
from test_worker import doc_row, make_doc

from omnilens_api import worker
from omnilens_api.ingest.incremental import batches
from omnilens_api.ingest.layout import Block, ParsedPdf, heading_path, update_headings
from omnilens_api.ingest.pdf import extract_pages

PAGES = [
    "# Pricing",
    "## Fees\nA fee of 4.50 applies.",
    "## Refunds\nWithin 30 days.",
    "Paid by card.",
    "# Shipping\nFive days.",
]


class LevelParser:
    """Like Docling, reads '#' and '##' lines as headings with a level. Records each call."""

    def __init__(self, fail_on: str | None = None, figures: bool = False):
        self.calls: list[int] = []
        self.fail_on, self.figures = fail_on, figures

    def parse(self, data):
        pages = extract_pages(data)
        self.calls.append(len(pages))
        blocks, stack = [], []
        for p in pages:
            if self.fail_on and self.fail_on in p.text:
                raise RuntimeError("crashed here")
            for line in p.text.splitlines():
                hashes = len(line) - len(line.lstrip("#"))
                if hashes:
                    title = line.lstrip("# ")
                    stack = update_headings(stack, title, hashes)
                    path = heading_path(stack)
                    blocks.append(Block(p.number, "text", title, None, None, path, True, hashes))
                else:
                    blocks.append(
                        Block(p.number, "text", line, (0, 0, 1, 1), None, heading_path(stack))
                    )
            if self.figures:
                blocks.append(Block(p.number, "figure", "", (0, 0, 1, 1), b"png"))
        return ParsedPdf(len(pages), blocks)


def run(uploads, parser, times=1, llm=None, cap=20, stop=False, batch_pages=2):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(
                engine, FakeEmbedder(), uploads, parser, llm, cap, batch_pages=batch_pages
            )
            if stop:
                ctx.stop.set()
            for _ in range(times):
                await worker.run_once(ctx)
        finally:
            await engine.dispose()

    asyncio.run(go())


def chunks(db, doc_id):
    return db.execute(
        "SELECT c.page_number, c.kind, c.content, p.content, c.embedding::text FROM chunks c"
        " LEFT JOIN parents p ON p.id = c.parent_id WHERE c.document_id = %s ORDER BY chunk_index",
        (doc_id,),
    ).fetchall()


def saved(db):
    return db.execute("SELECT first_page FROM ingest_slices ORDER BY 1").fetchall()


def test_batches_never_cross_a_reused_page():
    assert batches([[1, 2, 3], [7]], 2) == [[1, 2], [3], [7]]


def test_batches_give_exactly_the_same_chunks_as_one_go(db, uploads):
    whole = make_doc(db, uploads, make_pdf(PAGES))
    run(uploads, LevelParser(), batch_pages=100)
    expected = chunks(db, whole)
    db.execute("DELETE FROM documents")
    split = make_doc(db, uploads, make_pdf(PAGES))
    parser = LevelParser()
    run(uploads, parser)
    assert parser.calls == [2, 2, 1]
    assert chunks(db, split) == expected
    # Page 3 opens a batch with a level-2 heading: it must still sit under "Pricing".
    assert any(r[0] == 3 and "Pricing › Refunds" in r[2] for r in expected)
    assert saved(db) == []  # nothing left behind


def test_a_crash_resumes_after_the_last_saved_batch(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf(PAGES))
    run(uploads, LevelParser(fail_on="Shipping"))
    assert doc_row(db, doc_id)[0] == "queued" and saved(db) == [(1,), (3,)]
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0  # not visible yet

    db.execute("UPDATE jobs SET run_at = now()")
    parser = LevelParser()
    run(uploads, parser)
    assert doc_row(db, doc_id)[0] == "ready"
    assert parser.calls == [1]  # only page 5


def test_saved_progress_resets_the_attempt_counter(db, uploads):
    make_doc(db, uploads, make_pdf(PAGES))
    db.execute("UPDATE jobs SET attempts = 2")  # this run is the last of 3 attempts
    run(uploads, LevelParser(fail_on="Shipping"))
    assert db.execute("SELECT status, attempts FROM jobs").fetchone() == ("queued", 1)


def test_progress_made_with_other_settings_is_not_reused(db, uploads):
    make_doc(db, uploads, make_pdf(PAGES))
    run(uploads, LevelParser(fail_on="Shipping"))
    db.execute("UPDATE jobs SET run_at = now()")
    parser = LevelParser()
    run(uploads, parser, llm=FakeLLM())  # figures can be read now: start over
    assert parser.calls == [2, 2, 1]


def test_a_long_pdf_lets_a_waiting_one_go_first(db, uploads):
    long = make_doc(db, uploads, make_pdf(PAGES), "long.pdf")
    short = make_doc(db, uploads, make_pdf(["Just one page."]), "short.pdf")
    parser = LevelParser()
    run(uploads, parser, times=2)
    assert (doc_row(db, long)[0], doc_row(db, short)[0]) == ("queued", "ready")
    run(uploads, parser)  # nobody is waiting now: finish without another pause
    assert doc_row(db, long)[0] == "ready"
    assert parser.calls == [2, 1, 2, 1]  # no page was parsed twice


def test_shutdown_pauses_after_the_current_batch(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf(PAGES))
    run(uploads, LevelParser(), stop=True)
    assert doc_row(db, doc_id)[0] == "queued" and saved(db) == [(1,)]
    assert db.execute("SELECT status, attempts FROM jobs").fetchone() == ("queued", 0)


def test_figures_are_not_described_again_and_the_cap_is_per_document(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf(PAGES))
    llm = FakeLLM()
    run(uploads, LevelParser(fail_on="Shipping", figures=True), llm=llm, cap=3)
    db.execute("UPDATE jobs SET run_at = now()")
    run(uploads, LevelParser(figures=True), llm=llm, cap=3)
    assert doc_row(db, doc_id)[0] == "ready"
    assert len(llm.image_calls) == 3  # 5 figures, cap 3, over two attempts


def test_one_bad_figure_alone_in_its_batch_does_not_fail_the_document(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf(["a", "b", "c"]))
    llm = FakeLLM()
    llm.image_replies = [RuntimeError("unreadable"), "ok", "ok"]
    run(uploads, LevelParser(figures=True), llm=llm, batch_pages=1)
    assert doc_row(db, doc_id)[0] == "ready"
    assert [r[0] for r in chunks(db, doc_id) if r[1] == "figure"] == [2, 3]


def test_reprocess_after_no_text_was_found_really_parses_again(db, uploads):
    make_doc(db, uploads, make_pdf([""]))
    run(uploads, LevelParser())
    assert db.execute("SELECT count(*) FROM ingest_runs").fetchone()[0] == 0
