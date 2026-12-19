"""The worker: runs ingest jobs, records outcomes, is safe to repeat."""

import asyncio
import hashlib
import os

from fakes import FakeEmbedder
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine

from omnilens_api import worker
from omnilens_api.ingest import pipeline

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


def run_worker(uploads, times=1, embedder=None) -> list[bool]:
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(engine, embedder or FakeEmbedder(), uploads)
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
    assert (status, error) == ("failed", "model hiccup")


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
