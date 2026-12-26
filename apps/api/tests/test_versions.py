"""ADRs 0035-0036: new versions reuse unchanged pages, and chats move to the new version."""

import asyncio
import os

import pytest
from fakes import FakeEmbedder, FakeLLM, FakeTranscriber
from helpers import ingest_pending_video, make_mp4
from pdf_factory import make_pdf
from sqlalchemy.ext.asyncio import create_async_engine

from omnilens_api import worker
from omnilens_api.ingest.layout import Block, ParsedPdf
from omnilens_api.ingest.pdf import extract_pages


class HeadingParser:
    """A stand-in for Docling with headings: a line starting with '# ' is a heading.
    Records how many pages each call was given, i.e. how much parsing work was done."""

    def __init__(self):
        self.calls: list[int] = []

    def parse(self, data):
        pages = extract_pages(data)
        self.calls.append(len(pages))
        blocks, heading = [], None
        for p in pages:
            for line in p.text.split("\n"):
                if line.startswith("# "):
                    heading = line[2:]
                    blocks.append(Block(p.number, "text", heading, None, None, heading, True))
                elif line.strip():
                    blocks.append(Block(p.number, "text", line, None, None, heading))
        return ParsedPdf(len(pages), blocks)


class CountingEmbedder(FakeEmbedder):
    def __init__(self):
        self.embedded: list[str] = []

    def embed_passages(self, texts):
        self.embedded += texts
        return super().embed_passages(texts)


def run_worker(client, parser, embedder):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(engine, embedder, client.app.state.uploads_dir, parser)
            while await worker.run_once(ctx):
                pass
        finally:
            await engine.dispose()

    asyncio.run(go())


P1 = "# Intro\nWelcome to the widget guide."
P2 = "Install the widget with two screws."
P3 = "# Pricing\nThe widget costs 4.50 euros."
P4 = "The gadget costs 9 euros."  # no heading of its own: it is still in Pricing


def upload(client, pages, name="guide.pdf"):
    return client.post("/documents", files={"file": (name, make_pdf(pages), "application/pdf")})


def upload_version(client, doc_id, pages, name="guide-v2.pdf"):
    return client.post(
        f"/documents/{doc_id}/versions",
        files={"file": (name, make_pdf(pages), "application/pdf")},
    )


def chunks(db, doc_id):
    return db.execute(
        "SELECT page_number, chunk_index, content, embedding::text FROM chunks "
        "WHERE document_id = %s ORDER BY chunk_index",
        (doc_id,),
    ).fetchall()


@pytest.fixture
def v1(make_client):
    client = make_client(llm=FakeLLM(["x"]))
    parser, embedder = HeadingParser(), CountingEmbedder()
    v1 = upload(client, [P1, P2, P3]).json()["id"]
    run_worker(client, parser, embedder)
    assert parser.calls == [3]  # a first version is parsed whole, as before
    return client, v1


def test_new_version_parses_only_changed_pages_and_copies_the_rest(v1, db):
    client, v1_id = v1
    parser, embedder = HeadingParser(), CountingEmbedder()
    v2 = upload_version(client, v1_id, [P1, P2 + " Use the red ones.", P3, P4]).json()
    assert (v2["version"], v2["version_of"], v2["status"]) == (2, v1_id, "queued")
    run_worker(client, parser, embedder)

    assert parser.calls == [1, 1]  # page 2 (edited) and page 4 (new), each as its own run
    # Pages 1 and 3 were not re-embedded (page 2 does start with "Intro": its seeded heading).
    assert embedder.embedded and all(
        "Welcome" not in t and "4.50" not in t for t in embedder.embedded
    )
    old, new = chunks(db, v1_id), chunks(db, v2["id"])
    # Pages 1 and 3 were copied: same text AND the same vector, no embedding call for them.
    copied = {(r[2], r[3]) for r in new if r[0] in (1, 3)}
    assert copied == {(r[2], r[3]) for r in old if r[0] in (1, 3)}
    assert [r[1] for r in new] == list(range(len(new)))  # chunk_index = reading order
    assert [r[0] for r in new] == sorted(r[0] for r in new)
    # Page 4 was parsed alone, yet knows it sits under "Pricing" (the seeded heading).
    page4 = [r[2] for r in new if r[0] == 4]
    assert page4 and all(c.startswith("Pricing") for c in page4)
    page2 = [r[2] for r in new if r[0] == 2]
    assert page2 and all(c.startswith("Intro") and "red ones" in c for c in page2)


def test_an_inserted_page_only_renumbers_the_pages_after_it(v1, db):
    client, v1_id = v1
    parser = HeadingParser()
    v2 = upload_version(client, v1_id, ["Cover page", P1, P2, P3]).json()
    run_worker(client, parser, CountingEmbedder())
    assert parser.calls == [1]  # only the new cover page
    new = chunks(db, v2["id"])
    assert {r[0] for r in new if "4.50" in r[2]} == {4}  # was page 3, now page 4


def test_chats_move_to_the_new_version_when_it_is_ready_not_before(v1):
    client, v1_id = v1
    cid = client.post("/conversations", json={"document_ids": [v1_id]}).json()["id"]
    v2 = upload_version(client, v1_id, [P1, P2, P3, P4]).json()
    # Still processing: the chat keeps v1, so it never has nothing to search.
    assert client.get(f"/conversations/{cid}").json()["document_ids"] == [v1_id]
    run_worker(client, HeadingParser(), CountingEmbedder())
    assert client.get(f"/conversations/{cid}").json()["document_ids"] == [v2["id"]]


def test_library_marks_old_versions_superseded_and_keeps_their_file(v1):
    client, v1_id = v1
    v2 = upload_version(client, v1_id, [P1, P2, P3, P4]).json()
    run_worker(client, HeadingParser(), CountingEmbedder())
    docs = {d["id"]: d for d in client.get("/documents").json()}
    assert docs[v1_id]["superseded"] is True and docs[v2["id"]]["superseded"] is False
    assert client.get(f"/documents/{v1_id}/file").status_code == 200  # old citations still open


def test_version_upload_errors(v1, db, uploads):
    client, v1_id = v1
    assert upload_version(client, 999, [P1]).status_code == 404
    assert upload_version(client, v1_id, [P1, P2, P3]).status_code == 409  # same bytes as v1
    files_before = set(uploads.iterdir())
    resp = client.post(
        f"/documents/{v1_id}/versions", files={"file": ("v.mp4", make_mp4(), "video/mp4")}
    )
    assert resp.status_code == 415
    assert set(uploads.iterdir()) == files_before  # the rejected file was not kept
    v2 = upload_version(client, v1_id, [P1, P4]).json()
    resp = upload_version(client, v1_id, [P4, P1])  # v1 is no longer the newest
    assert resp.status_code == 409 and v2["version"] == 2


def test_previous_version_without_fingerprints_is_parsed_in_full(v1, db):
    """Documents ingested before this step have no page rows: nothing to reuse, no error."""
    client, v1_id = v1
    db.execute("DELETE FROM pages WHERE document_id = %s", (v1_id,))
    parser = HeadingParser()
    upload_version(client, v1_id, [P1, P2, P3, P4])
    run_worker(client, parser, CountingEmbedder())
    assert parser.calls == [4]


def test_a_new_version_of_a_video_moves_chats_too(make_client):
    client = make_client(llm=FakeLLM(["x"]))
    first = client.post("/documents", files={"file": ("m.mp4", make_mp4(), "video/mp4")}).json()
    ingest_pending_video(client, FakeTranscriber())
    cid = client.post("/conversations", json={"document_ids": [first["id"]]}).json()["id"]
    second = client.post(
        f"/documents/{first['id']}/versions",
        files={"file": ("m2.mp4", make_mp4(b"v2"), "video/mp4")},
    ).json()
    ingest_pending_video(client, FakeTranscriber())
    assert client.get(f"/conversations/{cid}").json()["document_ids"] == [second["id"]]
