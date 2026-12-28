"""users, login sessions and an owner for documents and chats (ADR 0037)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The API lowercases emails before storing or looking them up, and the CHECK makes the
    # database refuse anything else, so `A@x.com` and `a@x.com` cannot be two accounts.
    op.execute(
        """
        CREATE TABLE users (
            id            bigserial PRIMARY KEY,
            email         text        NOT NULL UNIQUE CHECK (email = lower(email)),
            password_hash text        NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # One row per logged-in browser. Only a hash of the cookie's token is kept: someone who
    # reads this table still cannot log in as anyone.
    op.execute(
        """
        CREATE TABLE sessions (
            token_hash text        PRIMARY KEY,
            user_id    bigint      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX sessions_user_idx ON sessions (user_id)")
    # Nullable on purpose: rows from before accounts existed have no owner yet. No query
    # matches NULL, so nobody sees them until the first account claims them.
    op.execute(
        "ALTER TABLE documents ADD COLUMN user_id bigint REFERENCES users(id) ON DELETE CASCADE"
    )
    op.execute(
        "ALTER TABLE conversations ADD COLUMN user_id bigint REFERENCES users(id) ON DELETE CASCADE"
    )
    # "The same file = one document" now holds per user, not across users. This index also
    # serves "all my documents" (user_id is its first column).
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_sha256_key")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_user_sha256_key UNIQUE (user_id, sha256)"
    )
    # Delete checks whether any other user still needs the file on disk.
    op.execute("CREATE INDEX documents_sha256_idx ON documents (sha256)")
    op.execute("CREATE INDEX conversations_user_idx ON conversations (user_id, updated_at DESC)")


def downgrade() -> None:
    # Fails if two users hold the same file: going back would have to delete one of them.
    op.execute("DROP INDEX documents_sha256_idx")
    op.execute("DROP INDEX conversations_user_idx")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_user_sha256_key")
    op.execute("ALTER TABLE documents ADD CONSTRAINT documents_sha256_key UNIQUE (sha256)")
    op.execute("ALTER TABLE conversations DROP COLUMN user_id")
    op.execute("ALTER TABLE documents DROP COLUMN user_id")
    op.execute("DROP TABLE sessions")
    op.execute("DROP TABLE users")
