# 0037: Authentication: our own sessions, Argon2 password hashes

- **Date:** 2026-12-26
- **Phase:** P9 (brought forward: needed before any public deployment)
- **Status:** Accepted

## Context
The app had no login. Once public, anyone with the link could read or delete every document
and chat and spend the free Gemini quota. Users also need their own private data.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| A. Sessions in Postgres | Random token in a cookie, its hash in a table | Instant logout; `<video>` and pdf.js send the cookie by themselves | We own the security code; one lookup per request | Free, one small library | High |
| B. JWT | Signed token the API can verify alone | No session lookup | Hard to revoke; more ways to get wrong | Free | High |
| C. Supabase Auth / Clerk | A service keeps passwords and issues tokens | Less security code; email features ready-made | Vendor dependency; less learning | Free plans | Medium |

## Decision
We chose **A**, with `argon2-cffi` for password hashing. One web app and one API, so JWT's
stateless check buys nothing, and A teaches how login works.

- Cookie: `HttpOnly`, `SameSite=Lax`, `Secure` when `COOKIE_SECURE=1`, 7 days.
- The database stores SHA-256 of the session token, never the token itself.
- Sign up needs `SIGNUP_INVITE_CODE`; unset means sign up is closed.
- Data created before accounts existed goes to the first account.
- No email verification and no password reset (both need an email service).

## Consequences
- What gets easier: deploying publicly; per-user data.
- What gets harder / what we give up: every query must filter by owner; a forgotten password needs a manual fix.
- When we'd revisit this: if we need social login, password reset email, or several services sharing identity.

## What I learned
_To be written in the owner's own words._
