"""keep per-sentence times for video chunks

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A transcript chunk spans ~30 s and holds several sentences. start_s/end_s only locate the
    # chunk, so a citation could only ever say "somewhere from 00:25". This keeps each sentence's
    # own time: [{"s": 14.1, "e": 15.6, "t": "Next topic is shipping."}, ...]. NULL for PDF
    # chunks and for videos processed before this migration (re-process them to fill it).
    op.execute("ALTER TABLE chunks ADD COLUMN segments jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE chunks DROP COLUMN segments")
