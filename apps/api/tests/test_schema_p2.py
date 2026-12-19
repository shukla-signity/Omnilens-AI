"""Migration 0002: the new columns exist and the database itself rejects bad rows."""

import psycopg
import pytest

VEC = "[" + ",".join(["0"] * 384) + "]"


def _doc(db, **cols):
    cols.setdefault("filename", "a.pdf")
    cols.setdefault("sha256", "x" * 64)
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    return db.execute(
        f"INSERT INTO documents ({names}) VALUES ({marks}) RETURNING id",  # noqa: S608
        tuple(cols.values()),
    ).fetchone()[0]


def _chunk(db, doc_id, **cols):
    cols.setdefault("chunk_index", 0)
    cols.setdefault("content", "hello")
    names = ", ".join(["document_id", "embedding", *cols])
    marks = ", ".join(["%s", "%s::vector", *["%s"] * len(cols)])
    db.execute(
        f"INSERT INTO chunks ({names}) VALUES ({marks})",  # noqa: S608
        (doc_id, VEC, *cols.values()),
    )


def test_new_document_defaults_to_queued_pdf(db):
    doc_id = _doc(db)
    media_type, status = db.execute(
        "SELECT media_type, status FROM documents WHERE id = %s", (doc_id,)
    ).fetchone()
    assert (media_type, status) == ("pdf", "queued")


def test_video_document_has_no_page_count(db):
    doc_id = _doc(db, filename="m.mp4", sha256="y" * 64, media_type="video", duration_s=61.5)
    assert doc_id


def test_rejects_unknown_status(db):
    with pytest.raises(psycopg.errors.CheckViolation):
        _doc(db, status="bogus")


def test_chunk_needs_a_page_or_a_time(db):
    doc_id = _doc(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        _chunk(db, doc_id)  # no page_number, no start_s


def test_transcript_chunk_with_times_is_accepted(db):
    doc_id = _doc(db, media_type="video")
    _chunk(db, doc_id, kind="transcript", start_s=1.0, end_s=4.5)


def test_rejects_end_before_start(db):
    doc_id = _doc(db, media_type="video")
    with pytest.raises(psycopg.errors.CheckViolation):
        _chunk(db, doc_id, kind="transcript", start_s=5.0, end_s=1.0)


def test_table_chunk_stores_bbox(db):
    doc_id = _doc(db)
    _chunk(db, doc_id, kind="table", page_number=2, bbox='{"l":0.1,"t":0.2,"r":0.9,"b":0.4}')
    (r,) = db.execute("SELECT (bbox->>'r')::float FROM chunks").fetchone()
    assert r == 0.9


def test_jobs_defaults(db):
    db.execute("INSERT INTO jobs (kind) VALUES ('ingest_pdf')")
    status, attempts, max_attempts = db.execute(
        "SELECT status, attempts, max_attempts FROM jobs"
    ).fetchone()
    assert (status, attempts, max_attempts) == ("queued", 0, 3)


def test_scan_is_an_allowed_chunk_kind(db):
    doc_id = _doc(db)
    _chunk(db, doc_id, kind="scan", page_number=1)
