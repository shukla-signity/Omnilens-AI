"""a document has at most one next version

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Two uploads at once could both pass the "is there a newer version?" check. If that ever
    # happened, keep the latest upload as the successor; the others become ordinary documents.
    op.execute(
        """
        UPDATE documents d SET version_of = NULL, version = 1
        WHERE d.version_of IS NOT NULL AND EXISTS (
            SELECT 1 FROM documents n WHERE n.version_of = d.version_of AND n.id > d.id
        )
        """
    )
    op.execute("DROP INDEX documents_version_of_idx")
    op.execute("CREATE UNIQUE INDEX documents_one_successor_idx ON documents (version_of)")


def downgrade() -> None:
    op.execute("DROP INDEX documents_one_successor_idx")
    op.execute("CREATE INDEX documents_version_of_idx ON documents (version_of)")
