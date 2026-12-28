# Accounts: sign up, login and private data (brought forward from P9)

## What we built
Email + password accounts with an invite code, a session cookie, and an owner on every
document and chat (ADR 0037).

## Concepts
- **Authentication vs authorization:** "who are you?" (login) vs "may you see this?"
  (the `user_id` condition in every query). Most of the work was the second.
- **Password hashing:** we store an Argon2id hash. It is one-way, salted, and deliberately
  slow, so a stolen table is expensive to guess. A fast hash (SHA-256) would be wrong here.
- **Session:** after login the browser holds a random token; the database holds its hash.
  Logout deletes the row, so the token dies at once. SHA-256 is fine for the token because
  256 random bits cannot be guessed.
- **Cookie flags:** `HttpOnly` (scripts cannot read it), `SameSite=Lax` (not sent on other
  sites' POSTs, which blocks CSRF), `Secure` (HTTPS only).
- **IDOR (insecure direct object reference):** being logged in, then asking for
  `/documents/7` that is not yours. Stopped by filtering on the owner, answering 404.

## One request
```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant D as Postgres
  B->>A: POST /auth/login (email, password)
  A->>D: read password hash, verify with Argon2
  A->>D: INSERT session (hash of new token)
  A-->>B: Set-Cookie: session=token
  B->>A: GET /documents (cookie sent automatically)
  A->>D: session hash -> user id
  A->>D: SELECT ... WHERE user_id = that id
  A-->>B: only your documents
```

## Gotchas
- Files were deduplicated by hash across everyone: a second user would have received the
  first user's record. Uniqueness is now per user, and a shared file is deleted only with
  its last owner.
- Attaching a document to a chat was a second door to it: it needs the ownership check too.
- "Search all documents" had to become "search all *my* documents".

## Not solved
No password reset or email verification. The rate limit is per IP and must be rechecked
behind a hosting proxy. Deleting a file and uploading the same bytes at the same instant can
still race (as before).

## Interview questions
1. **Why sessions and not JWT?** One web app and one API, so nothing needs to verify a token
   without the database, and sessions can be revoked at once.
2. **Why is Argon2 slow on purpose?** To make each guess costly for someone who stole the hashes.
3. **Why store a hash of the session token?** A leaked database then cannot be used to log in.
4. **Why answer 404 instead of 403 for another user's document?** 403 confirms that it exists.
5. **How do you know users are isolated?** Tests where user B tries each of user A's ids, a
   test that every private route answers 401, and removing one filter to see a test fail.
