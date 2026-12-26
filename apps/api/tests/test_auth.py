"""Sign up, log in, log out and the session cookie (ADR 0037)."""

import pytest
from conftest import INVITE_CODE, PASSWORD, log_in


def signup(client, email="new@example.com", password=PASSWORD, code=INVITE_CODE):
    body = {"email": email, "password": password, "invite_code": code}
    return client.post("/auth/signup", json=body)


@pytest.fixture
def anon(make_client):
    return make_client(login=False)


def test_signup_logs_you_in_with_a_protected_cookie(anon):
    resp = signup(anon, email="  New@Example.COM ")
    assert resp.status_code == 201
    assert resp.json()["email"] == "new@example.com"
    cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert anon.get("/auth/me").json()["email"] == "new@example.com"


def test_cookie_is_https_only_when_configured(anon, monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "1")
    assert "secure" in signup(anon).headers["set-cookie"].lower()


def test_neither_the_password_nor_the_token_is_stored(anon, db):
    signup(anon)
    (password_hash,) = db.execute("SELECT password_hash FROM users").fetchone()
    assert password_hash.startswith("$argon2id$") and PASSWORD not in password_hash
    (token_hash,) = db.execute("SELECT token_hash FROM sessions").fetchone()
    assert token_hash != anon.cookies["session"]


@pytest.mark.parametrize("code", ["", "wrong", "test-invite "])
def test_wrong_invite_code_creates_nothing(anon, db, code):
    assert signup(anon, code=code).status_code == 403
    assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 0


def test_signup_is_closed_when_no_invite_code_is_configured(anon, monkeypatch):
    monkeypatch.delenv("SIGNUP_INVITE_CODE")
    assert signup(anon, code="").status_code == 403


@pytest.mark.parametrize(
    "email, password",
    [("not-an-email", PASSWORD), ("a@b", PASSWORD), ("a@b.co", "short"), ("a@b.co", "x" * 129)],
)
def test_bad_signup_input_is_rejected(anon, email, password):
    assert signup(anon, email=email, password=password).status_code == 422


def test_an_email_can_be_used_once_whatever_its_case(anon):
    assert signup(anon).status_code == 201
    assert signup(anon, email="NEW@example.com").status_code == 409


def test_wrong_password_and_unknown_email_look_the_same(anon):
    signup(anon)
    anon.cookies.clear()
    wrong = anon.post("/auth/login", json={"email": "new@example.com", "password": "nope-nope"})
    unknown = anon.post("/auth/login", json={"email": "who@example.com", "password": "nope-nope"})
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())
    assert wrong.status_code == 401
    assert "set-cookie" not in wrong.headers


def test_logout_ends_the_session_on_the_server(client):
    token = client.cookies["session"]
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/auth/me").status_code == 401
    # A copy of the old cookie (stolen, say) is useless too.
    client.cookies.set("session", token)
    assert client.get("/auth/me").status_code == 401


def test_an_expired_session_is_refused(client, db):
    db.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert client.get("/auth/me").status_code == 401


def test_a_made_up_token_is_refused(anon):
    anon.cookies.set("session", "made-up")
    assert anon.get("/documents").status_code == 401


def test_first_account_gets_the_data_from_before_accounts(anon, db):
    db.execute("INSERT INTO documents (filename, sha256) VALUES ('old.pdf', 'a')")
    db.execute("INSERT INTO conversations (title) VALUES ('old chat')")
    log_in(anon, "first@example.com")
    assert [d["filename"] for d in anon.get("/documents").json()] == ["old.pdf"]
    assert [c["title"] for c in anon.get("/conversations").json()] == ["old chat"]

    anon.cookies.clear()
    log_in(anon, "second@example.com")
    assert anon.get("/documents").json() == []
    assert anon.get("/conversations").json() == []


PUBLIC = {"/health", "/hello", "/auth/signup", "/auth/login", "/auth/logout"}


def test_every_other_route_needs_a_login(anon):
    """Guards the future: a new route without a login check fails here."""
    paths = anon.get("/openapi.json").json()["paths"]
    checked = 0
    for path, operations in paths.items():
        if path in PUBLIC:
            continue
        url = path.replace("{document_id}", "1").replace("{conversation_id}", "1")
        for method in operations:
            # Valid-looking input, so the answer is about the login and not the input.
            kwargs = {}
            if method in ("post", "patch"):
                kwargs["json"] = {"title": "t", "document_ids": [1], "question": "q"}
            if path in ("/documents", "/documents/{document_id}/versions") and method == "post":
                kwargs = {"files": {"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}}
            params = {"q": "x"} if path == "/search" else {}
            resp = anon.request(method.upper(), url, params=params, **kwargs)
            assert resp.status_code == 401, (method, path, resp.status_code)
            checked += 1
    assert checked >= 15
