def upload(client, data: bytes, name: str = "doc.pdf", content_type: str = "application/pdf"):
    """POST a PDF to /documents the way a browser form would."""
    return client.post("/documents", files={"file": (name, data, content_type)})


def ingest_pending(client) -> None:
    """Run the worker until the queue is empty, so a test can search what it just uploaded."""
    import asyncio
    import os

    from fakes import FakeEmbedder
    from sqlalchemy.ext.asyncio import create_async_engine

    from omnilens_api import worker

    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(engine, FakeEmbedder(), client.app.state.uploads_dir)
            while await worker.run_once(ctx):
                pass
        finally:
            await engine.dispose()

    asyncio.run(go())


def upload_and_ingest(client, data: bytes, name: str = "doc.pdf"):
    """Upload, then let the worker finish. Returns the upload response."""
    resp = upload(client, data, name)
    ingest_pending(client)
    return resp


def make_mp4(extra: bytes = b"") -> bytes:
    """Bytes that LOOK like an MP4 to the upload check: a `ftyp` box at offset 4.

    Not playable: the fake transcriber never decodes it. The real decoder is exercised by
    the integration test, which builds a genuine file with PyAV.
    """
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + extra


def upload_video(client, data: bytes | None = None, name: str = "meeting.mp4"):
    return client.post("/documents", files={"file": (name, data or make_mp4(), "video/mp4")})


def ingest_pending_video(client, transcriber) -> None:
    """Like `ingest_pending`, with a fake speech-to-text model on the worker."""
    import asyncio
    import os

    from fakes import FakeEmbedder
    from sqlalchemy.ext.asyncio import create_async_engine

    from omnilens_api import worker

    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        try:
            ctx = worker.Context(
                engine,
                FakeEmbedder(),
                client.app.state.uploads_dir,
                transcriber=transcriber,
            )
            while await worker.run_once(ctx):
                pass
        finally:
            await engine.dispose()

    asyncio.run(go())
