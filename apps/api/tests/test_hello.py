"""API tests. /hello hits the real test Postgres (see conftest.py)."""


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
