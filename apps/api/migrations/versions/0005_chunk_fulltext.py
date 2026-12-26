"""full-text index on chunk content for keyword search (ADR 0027)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A STORED generated column: Postgres recomputes it whenever `content` changes, so the
    # ingest code does not have to know it exists. to_tsvector lower-cases, drops stop words
    # and stems ("returning" -> "return"). The GIN index maps each token to the chunks that
    # contain it (an inverted index), which is what makes keyword search fast.
    op.execute(
        "ALTER TABLE chunks ADD COLUMN tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', content)) STORED"
    )
    op.execute("CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX chunks_tsv_idx")
    op.execute("ALTER TABLE chunks DROP COLUMN tsv")
