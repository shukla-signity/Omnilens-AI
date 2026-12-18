"""API tests. /hello hits the real Postgres from docker compose (or the CI service)."""

import pytest
from fastapi.testclient import TestClient

from omnilens_api.main import app


@pytest.fixture
def client():
    # Using TestClient as a context manager runs the app's lifespan
    # (creates and disposes the DB engine), exactly like a real server start.
    with TestClient(app) as c:
        yield c


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_hello_reads_from_postgres(client):
    resp = client.get("/hello")
    assert resp.status_code == 200
    body = resp.json()
    assert body["postgres"].startswith("18.")
    assert body["pgvector"] == "0.8.7"
