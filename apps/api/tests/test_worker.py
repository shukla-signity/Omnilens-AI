"""The worker: runs ingest jobs, records outcomes, is safe to repeat."""

import asyncio
import hashlib
import os

from fakes import FakeEmbedder
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine

from omnilens_api import worker
from omnilens_api.ingest import pipeline
from omnilens_api.ingest.layout import PypdfParser

TEXT = "Refund policy. Customers may return any item within 30 days for a full refund."


def make_doc(db, uploads, data: bytes, name="a.pdf") -> int:
    """What the upload endpoint will do: file on disk + document row + job."""
    sha = hashlib.sha256(data).hexdigest()
    uploads.mkdir(parents=True, exist_ok=True)
    pipeline.original_path(uploads, sha).write_bytes(data)
    doc_id = db.execute(
        "INSERT INTO documents (filename, sha256) VALUES (%s, %s) RETURNING id", (name, sha)
    ).fetchone()[0]
    db.execute(
        "INSERT INTO jobs (kind, payload) VALUES ('ingest_pdf', %s::jsonb)",
        (f'{{"document_id": {doc_id}}}',),
    )
    return doc_id


def run_worker(uploads, times=1, embedder=None, parser=None) -> list[bool]:
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(
                engine, embedder or FakeEmbedder(), uploads, parser or PypdfParser()
            )
            return [await worker.run_once(ctx) for _ in range(times)]
        finally:
            await engine.dispose()

    return asyncio.run(go())


def doc_row(db, doc_id):
    return db.execute(
        "SELECT status, error, page_count FROM documents WHERE id = %s", (doc_id,)
    ).fetchone()


def test_worker_ingests_a_pdf(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT, "Shipping takes five business days."]))
    assert run_worker(uploads) == [True]

    assert doc_row(db, doc_id) == ("ready", None, 2)
    pages = db.execute("SELECT page_number FROM chunks ORDER BY chunk_index").fetchall()
    assert [p[0] for p in pages] == [1, 2]
    assert db.execute("SELECT status FROM jobs").fetchone()[0] == "done"


def test_idle_worker_returns_false(db, uploads):
    assert run_worker(uploads) == [False]


def test_running_the_same_job_twice_does_not_duplicate_chunks(db, uploads):
    """Idempotency: a lease-expired job runs again after the first attempt half-finished."""
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_worker(uploads)
    db.execute("UPDATE jobs SET status = 'queued', run_at = now()")  # simulate a re-run
    run_worker(uploads)
    assert (
        db.execute("SELECT count(*) FROM chunks WHERE document_id = %s", (doc_id,)).fetchone()[0]
        == 1
    )


def test_pdf_without_text_fails_immediately_without_retries(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([""]))
    run_worker(uploads)

    status, error, _ = doc_row(db, doc_id)
    assert status == "failed"
    assert "No extractable text" in error
    job_status, attempts = db.execute("SELECT status, attempts FROM jobs").fetchone()
    assert (job_status, attempts) == ("failed", 1)  # permanent: no retry


def test_missing_original_file_is_a_permanent_failure(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    for f in uploads.iterdir():
        f.unlink()
    run_worker(uploads)
    assert doc_row(db, doc_id)[0] == "failed"


class FlakyEmbedder(FakeEmbedder):
    def __init__(self, failures: int):
        self.failures = failures

    def embed_passages(self, texts):
        if self.failures:
            self.failures -= 1
            raise RuntimeError("model hiccup")
        return super().embed_passages(texts)


def test_transient_error_is_retried_and_then_succeeds(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    flaky = FlakyEmbedder(failures=1)

    run_worker(uploads, embedder=flaky)
    assert doc_row(db, doc_id)[0] == "queued"  # back in line, not failed
    assert db.execute("SELECT status, error FROM jobs").fetchone() == ("queued", "model hiccup")

    db.execute("UPDATE jobs SET run_at = now()")  # backoff time has passed
    run_worker(uploads, embedder=flaky)
    assert doc_row(db, doc_id)[0] == "ready"
    assert db.execute("SELECT attempts FROM jobs").fetchone()[0] == 2


def test_transient_error_gives_up_after_max_attempts(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    db.execute("UPDATE jobs SET max_attempts = 1")
    run_worker(uploads, embedder=FlakyEmbedder(failures=99))

    status, error, _ = doc_row(db, doc_id)
    assert status == "failed" and error.startswith("Processing failed (RuntimeError)")
    assert db.execute("SELECT error FROM jobs").fetchone()[0] == "model hiccup"


def test_database_failure_while_storing_chunks_leaves_no_chunks(db, uploads):
    # NaN is rejected by pgvector at INSERT time, i.e. after the old chunks were deleted.
    # The whole transaction must roll back: nothing half-stored, document marked failed.
    class NaNEmbedder(FakeEmbedder):
        def embed_passages(self, texts):
            return [[float("nan")] * 384 for _ in texts]

    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    db.execute("UPDATE jobs SET max_attempts = 1")
    run_worker(uploads, embedder=NaNEmbedder())

    assert doc_row(db, doc_id)[0] == "failed"
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0


class FakeLayoutParser:
    """Stands in for Docling: returns a heading, a table and a paragraph with boxes."""

    def parse(self, data):
        from omnilens_api.ingest.layout import Block, ParsedPdf

        return ParsedPdf(
            2,
            [
                Block(1, "text", "Price list", (0.1, 0.1, 0.5, 0.15)),
                Block(
                    1,
                    "table",
                    "| Item | Price |\n| --- | --- |\n| Widget | 4.50 |",
                    (0.1, 0.2, 0.9, 0.4),
                ),
                Block(2, "text", "Shipping takes five days.", (0.1, 0.1, 0.9, 0.2)),
            ],
        )


def test_layout_parser_output_is_stored_with_kind_and_bbox(db, uploads):
    # Two real pages: the page count now comes from the file itself (fingerprints), not the
    # parser, and the fake parser's blocks sit on pages 1 and 2.
    doc_id = make_doc(db, uploads, make_pdf([TEXT, "Shipping takes five days."]))
    run_worker(uploads, parser=FakeLayoutParser())

    assert doc_row(db, doc_id) == ("ready", None, 2)
    rows = db.execute(
        "SELECT page_number, kind, content, bbox FROM chunks ORDER BY chunk_index"
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(1, "text"), (1, "table"), (2, "text")]
    assert "| Widget | 4.50 |" in rows[1][2]
    assert rows[1][3] == {"l": 0.1, "t": 0.2, "r": 0.9, "b": 0.4}


def test_pypdf_chunks_have_no_bbox(db, uploads):
    make_doc(db, uploads, make_pdf([TEXT]))
    run_worker(uploads)
    assert db.execute("SELECT kind, bbox FROM chunks").fetchone() == ("text", None)


class ImageParser:
    """A parser that finds one text paragraph, one figure and one scanned page."""

    def parse(self, data):
        from omnilens_api.ingest.layout import Block, ParsedPdf

        return ParsedPdf(
            3,
            [
                Block(1, "text", "Quarterly revenue is discussed below.", (0.1, 0.1, 0.9, 0.2)),
                Block(1, "figure", "", (0.1, 0.3, 0.9, 0.6), b"png-1"),
                Block(3, "scan", "", None, b"png-3"),
            ],
        )


def run_with_llm(uploads, llm, parser=None, cap=20):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(engine, FakeEmbedder(), uploads, parser or ImageParser(), llm, cap)
            return await worker.run_once(ctx)
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_figures_and_scans_are_described_and_stored(db, uploads):
    from fakes import FakeLLM

    llm = FakeLLM()
    llm.image_replies = [
        "Line chart of revenue rising each quarter.",
        "Scanned refund policy text.",
    ]
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_with_llm(uploads, llm)

    assert doc_row(db, doc_id)[0] == "ready"
    rows = db.execute(
        "SELECT page_number, kind, content FROM chunks ORDER BY chunk_index"
    ).fetchall()
    assert rows == [
        (1, "text", "Quarterly revenue is discussed below."),
        (1, "figure", "Line chart of revenue rising each quarter."),
        (3, "scan", "Scanned refund policy text."),
    ]


def test_without_a_vision_model_the_text_still_ingests(db, uploads):
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_with_llm(uploads, llm=None)
    assert doc_row(db, doc_id)[0] == "ready"
    assert [r[0] for r in db.execute("SELECT kind FROM chunks").fetchall()] == ["text"]


def test_a_document_of_only_scans_and_no_vision_model_fails_with_a_clear_reason(db, uploads):
    class OnlyScan:
        def parse(self, data):
            from omnilens_api.ingest.layout import Block, ParsedPdf

            return ParsedPdf(1, [Block(1, "scan", "", None, b"png")])

    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_with_llm(uploads, llm=None, parser=OnlyScan())
    status, error, _ = doc_row(db, doc_id)
    assert status == "failed" and "GEMINI_API_KEY" in error


def test_vision_quota_exhaustion_retries_the_job_instead_of_losing_figures(db, uploads):
    from fakes import FakeLLM

    llm = FakeLLM()
    llm.image_replies = [RuntimeError("429 quota")] * 2
    doc_id = make_doc(db, uploads, make_pdf([TEXT]))
    run_with_llm(uploads, llm)
    assert doc_row(db, doc_id)[0] == "queued"  # will retry after backoff
    assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0
