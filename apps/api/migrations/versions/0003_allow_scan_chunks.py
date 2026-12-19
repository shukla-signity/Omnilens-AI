"""allow chunk kind 'scan' (a scanned page transcribed by the vision model)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Postgres cannot edit a CHECK in place: drop it and add the wider one.
    op.execute("ALTER TABLE chunks DROP CONSTRAINT chunks_kind_check")
    op.execute(
        "ALTER TABLE chunks ADD CONSTRAINT chunks_kind_check "
        "CHECK (kind IN ('text', 'table', 'figure', 'scan', 'transcript'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM chunks WHERE kind = 'scan'")
    op.execute("ALTER TABLE chunks DROP CONSTRAINT chunks_kind_check")
    op.execute(
        "ALTER TABLE chunks ADD CONSTRAINT chunks_kind_check "
        "CHECK (kind IN ('text', 'table', 'figure', 'transcript'))"
    )
