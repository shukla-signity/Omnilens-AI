"""Passwords, login sessions and "who is making this request?" (ADR 0037).

Authentication (who are you) lives here. Authorization (what may you touch) is the
`user_id` condition in each route's SQL.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from omnilens_api.db import Conn

COOKIE_NAME = "session"
SESSION_LIFETIME = timedelta(days=7)

# Argon2id with the library's defaults: deliberately slow and memory-hungry, so guessing
# many passwords against a stolen hash is expensive. The salt and settings are stored
# inside the hash string itself.
_hasher = PasswordHasher()
# Verified when the email is unknown, so "no such user" takes as long as "wrong password"
# and response time does not reveal which emails have accounts.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def password_matches(password_hash: str | None, password: str) -> bool:
    """Slow by design: call it through asyncio.to_thread."""
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except VerifyMismatchError:
        return False
    return password_hash is not None


def _token_hash(token: str) -> str:
    # A plain fast hash is right here: the token is 256 random bits, so it cannot be guessed.
    return hashlib.sha256(token.encode()).hexdigest()


async def start_session(conn: AsyncConnection, user_id: int) -> str:
    """Store a new session and return the token for the cookie. The caller commits."""
    # Tidy this user's expired sessions while we are here, so the table does not only grow.
    await conn.execute(
        text("DELETE FROM sessions WHERE user_id = :u AND expires_at <= now()"), {"u": user_id}
    )
    token = secrets.token_urlsafe(32)
    await conn.execute(
        text(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (:h, :u, now() + :life)"
        ),
        {"h": _token_hash(token), "u": user_id, "life": SESSION_LIFETIME},
    )
    return token


async def end_session(conn: AsyncConnection, token: str) -> None:
    await conn.execute(
        text("DELETE FROM sessions WHERE token_hash = :h"), {"h": _token_hash(token)}
    )


@dataclass(frozen=True)
class User:
    id: int
    email: str


async def current_user(request: Request, conn: Conn) -> User:
    """FastAPI dependency: the logged-in user, or 401. Every private route takes it."""
    token = request.cookies.get(COOKIE_NAME)
    row = None
    if token:
        row = (
            await conn.execute(
                text(
                    "SELECT u.id, u.email FROM sessions s JOIN users u ON u.id = s.user_id"
                    " WHERE s.token_hash = :h AND s.expires_at > now()"
                ),
                {"h": _token_hash(token)},
            )
        ).first()
        # End the read transaction: routes start their own work on this same connection.
        await conn.rollback()
    if row is None:
        raise HTTPException(401, "Log in to continue")
    return User(row.id, row.email)


CurrentUser = Annotated[User, Depends(current_user)]
