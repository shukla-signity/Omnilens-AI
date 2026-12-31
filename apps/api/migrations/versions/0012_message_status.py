"""how each answer ended (audit A2, A3)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # An answer row now exists from the moment its question is asked:
    # pending -> complete, partial (cut off after some text) or failed (no text at all).
    # Existing rows were only ever saved when whole, so they default to complete.
    op.execute(
        "ALTER TABLE messages ADD COLUMN status text NOT NULL DEFAULT 'complete' "
        "CHECK (status IN ('pending', 'complete', 'partial', 'failed'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE messages DROP COLUMN status")
