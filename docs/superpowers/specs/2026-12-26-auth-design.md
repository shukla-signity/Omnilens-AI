# Sign up, login and per-user data

**Why:** the app is going to be deployed and had no login. See ADR 0037 for the choice.

**Goals:** sign up (email, password, invite code), login, logout; each user sees only their own
documents and chats.
**Non-goals:** email verification, password reset, social login, sharing between users, roles.
**Anti-goal:** any route through which one user can learn anything about another's data.

## Approaches
Own sessions (chosen), JWT, or a hosted service (Supabase/Clerk). Compared in ADR 0037.

## Design
- Tables `users`, `sessions`; `documents.user_id`, `conversations.user_id` (NULL = unclaimed,
  visible to nobody); uniqueness of files becomes `(user_id, sha256)`.
- Another user's id answers 404, not 403, so ids reveal nothing.
- Search and ask without a document or chat cover all of *my* documents.
- Identical files share one copy on disk; it is deleted with its last owner.
- nginx limits the rate of `/api/auth/`.

## Verification
Isolation tests (user B tries each of user A's ids), a test that every non-public route answers
401, and a two-browser check.
