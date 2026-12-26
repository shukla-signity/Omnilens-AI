"""/auth: sign up, log in, log out, "who am I" (ADR 0037)."""

import asyncio
import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from omnilens_api import auth
from omnilens_api.config import cookie_secure, signup_invite_code
from omnilens_api.db import Conn

router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    # The upper limit matters: hashing a megabyte "password" would be a cheap way to stall us.
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value: str) -> str:
        # A shape check only. Proving the address is real needs a verification email.
        value = value.strip().lower()
        local, _, domain = value.partition("@")
        if not local or "." not in domain or any(c.isspace() for c in value):
            raise ValueError("Enter a valid email address")
        return value


class SignupIn(Credentials):
    password: str = Field(min_length=8, max_length=128)
    invite_code: str = Field(max_length=200)


class UserOut(BaseModel):
    id: int
    email: str


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=int(auth.SESSION_LIFETIME.total_seconds()),
        httponly=True,  # JavaScript cannot read it, so an injected script cannot steal it
        samesite="lax",  # not sent on POSTs coming from other sites (CSRF)
        secure=cookie_secure(),  # HTTPS only, once deployed
        path="/",
    )


@router.post("/signup", response_model=UserOut, status_code=201)
async def signup(body: SignupIn, response: Response, conn: Conn) -> UserOut:
    expected = signup_invite_code()
    # compare_digest takes the same time however many characters match.
    if not expected or not hmac.compare_digest(body.invite_code.encode(), expected.encode()):
        raise HTTPException(403, "Wrong invite code")
    password_hash = await asyncio.to_thread(auth.hash_password, body.password)
    # One signup at a time, so only one account can ever be "the first".
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('signup'))"))
    first = (await conn.execute(text("SELECT NOT EXISTS (SELECT 1 FROM users)"))).scalar_one()
    user_id = (
        await conn.execute(
            text(
                "INSERT INTO users (email, password_hash) VALUES (:e, :p)"
                " ON CONFLICT (email) DO NOTHING RETURNING id"
            ),
            {"e": body.email, "p": password_hash},
        )
    ).scalar_one_or_none()
    if user_id is None:
        await conn.rollback()
        raise HTTPException(409, "An account with this email already exists")
    if first:
        # Documents and chats from before accounts existed belong to whoever set the app up.
        for table in ("documents", "conversations"):
            await conn.execute(
                text(f"UPDATE {table} SET user_id = :u WHERE user_id IS NULL"),  # noqa: S608
                {"u": user_id},
            )
    token = await auth.start_session(conn, user_id)
    await conn.commit()
    _set_cookie(response, token)
    return UserOut(id=user_id, email=body.email)


@router.post("/login", response_model=UserOut)
async def login(body: Credentials, response: Response, conn: Conn) -> UserOut:
    row = (
        await conn.execute(
            text("SELECT id, password_hash FROM users WHERE email = :e"), {"e": body.email}
        )
    ).first()
    await conn.rollback()  # don't hold a transaction open during the slow hash check
    ok = await asyncio.to_thread(
        auth.password_matches, row.password_hash if row else None, body.password
    )
    if not ok:
        # The same answer for both mistakes: it must not reveal which emails exist.
        raise HTTPException(401, "Wrong email or password")
    token = await auth.start_session(conn, row.id)
    await conn.commit()
    _set_cookie(response, token)
    return UserOut(id=row.id, email=body.email)


@router.post("/logout", status_code=204)
async def logout(request: Request, conn: Conn) -> Response:
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        await auth.end_session(conn, token)  # deleted on the server, not just in the browser
        await conn.commit()
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response


@router.get("/me", response_model=UserOut)
async def me(user: auth.CurrentUser) -> UserOut:
    return UserOut(id=user.id, email=user.email)
