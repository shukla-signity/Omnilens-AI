"""Shared test setup: an isolated, migrated test database.

Tests never touch the development database. Before anything else is imported, this file
points DATABASE_URL at `<name>_test`, creates that database if needed and runs the real
Alembic migrations on it, so the tests also prove the migrations work from scratch.
"""

import os
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from omnilens_api.main import create_app


def _setup_test_database() -> str:
    base = make_url(os.environ["DATABASE_URL"])
    test_name = f"{base.database}_test"
    test_url = base.set(database=test_name)
    # Plain libpq URLs for psycopg (it doesn't understand the "+psycopg" driver suffix).
    admin = base.set(drivername="postgresql", database="postgres")
    with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (test_name,)).fetchone()
        if not exists:
            c.execute(f'CREATE DATABASE "{test_name}"')  # noqa: S608 - name is ours, not user input
    os.environ["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
    command.upgrade(Config(str(Path(__file__).parent.parent / "alembic.ini")), "head")
    return test_url.set(drivername="postgresql").render_as_string(hide_password=False)


# Sign up is closed without a code (ADR 0037); tests use their own.
INVITE_CODE = "test-invite"
os.environ["SIGNUP_INVITE_CODE"] = INVITE_CODE
os.environ.pop("COOKIE_SECURE", None)  # TestClient talks plain http
PASSWORD = "test-password"  # noqa: S105


def log_in(client, email: str = "owner@example.com") -> int:
    """Sign up (or, if the account exists, log in) and keep the cookie. Returns the user id."""
    resp = client.post(
        "/auth/signup", json={"email": email, "password": PASSWORD, "invite_code": INVITE_CODE}
    )
    if resp.status_code == 409:
        resp = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


# Runs at import time, before any test creates an app (create_app reads DATABASE_URL).
SYNC_TEST_DB_URL = _setup_test_database()


@pytest.fixture
def db():
    """A plain synchronous connection to the (empty) test database for assertions."""
    with psycopg.connect(SYNC_TEST_DB_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE documents, chunks, jobs, conversations, users RESTART IDENTITY CASCADE"
        )
        yield conn


@pytest.fixture
def uploads(tmp_path):
    return tmp_path / "uploads"


@pytest.fixture
def make_client(db, uploads):
    """Factory: build an app with the fake embedder and a temp uploads directory.

    The client is logged in as owner@example.com; pass `login=False` for an anonymous one.
    """
    from fakes import FakeEmbedder, FakeReranker

    stack = []

    def _make(login: bool = True, **kwargs):
        kwargs.setdefault("embedder", FakeEmbedder())
        kwargs.setdefault("reranker", FakeReranker())
        kwargs.setdefault("uploads", uploads)
        cm = TestClient(create_app(**kwargs))
        stack.append(cm)
        client = cm.__enter__()  # runs lifespan: engine + embedder + uploads dir
        if login:
            log_in(client)
        return client

    yield _make
    for cm in reversed(stack):
        cm.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()
