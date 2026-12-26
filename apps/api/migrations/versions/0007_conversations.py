"""conversations: chat history and per-chat document sets (P3.5, ADR 0032)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A conversation is a workspace: its own history and its own documents.
    # `summary` is the rolling summary of turns that fell out of the memory window (ADR 0032);
    # `summary_through` is the last message id folded into it, so we never summarize a turn twice.
    op.execute(
        """
        CREATE TABLE conversations (
            id               bigserial PRIMARY KEY,
            title            text        NOT NULL DEFAULT 'New chat',
            summary          text        NOT NULL DEFAULT '',
            summary_through  bigint,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # One row per message. `condensed_query` is the standalone question that was actually
    # searched (ADR 0033), kept so query drift can be inspected. `sources` is a SNAPSHOT of what
    # was cited (text + location), so reprocessing a document can't break an old answer.
    op.execute(
        """
        CREATE TABLE messages (
            id               bigserial PRIMARY KEY,
            conversation_id  bigint  NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role             text    NOT NULL CHECK (role IN ('user', 'assistant')),
            content          text    NOT NULL,
            condensed_query  text,
            sources          jsonb,
            tokens_in        integer,
            tokens_out       integer,
            created_at       timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # Loading a thread = "this conversation's messages in order": one index serves it.
    op.execute("CREATE INDEX messages_conversation_idx ON messages (conversation_id, id)")
    # The chat's document set. Deleting either side removes the link, never the other side.
    op.execute(
        """
        CREATE TABLE conversation_documents (
            conversation_id  bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            document_id      bigint NOT NULL REFERENCES documents(id)     ON DELETE CASCADE,
            added_at         timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (conversation_id, document_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX conversation_documents_document_idx ON conversation_documents (document_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE conversation_documents")
    op.execute("DROP TABLE messages")
    op.execute("DROP TABLE conversations")
