"""parent chunks: search small pieces, answer from the bigger piece around them

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A parent is NOT embedded and NOT searched. It only holds the larger text that the LLM
    # reads once one of its children was found. It mirrors the chunk columns the prompt and
    # the citations need: page (PDF) or time range + per-sentence segments (video).
    op.execute(
        """
        CREATE TABLE parents (
            id           bigserial PRIMARY KEY,
            document_id  bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number  integer,
            content      text   NOT NULL,
            start_s      double precision,
            end_s        double precision,
            segments     jsonb,
            CONSTRAINT parents_has_location CHECK (page_number IS NOT NULL OR start_s IS NOT NULL),
            CONSTRAINT parents_times_ordered CHECK (
                end_s IS NULL OR (start_s IS NOT NULL AND end_s >= start_s)
            )
        )
        """
    )
    op.execute("CREATE INDEX parents_document_idx ON parents (document_id)")
    # NULL = a chunk with no parent (tables, figures, scans, and everything ingested before
    # this migration). Retrieval returns such a chunk as it is.
    op.execute(
        "ALTER TABLE chunks ADD COLUMN parent_id bigint REFERENCES parents(id) ON DELETE CASCADE"
    )
    op.execute("CREATE INDEX chunks_parent_idx ON chunks (parent_id)")


def downgrade() -> None:
    op.execute("ALTER TABLE chunks DROP COLUMN parent_id")
    op.execute("DROP TABLE parents")
