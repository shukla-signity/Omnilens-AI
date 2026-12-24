"""audio documents and the real MIME type of every stored file (P3.5 step 6)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Audio (MP3, WAV, M4A) goes through the same transcription pipeline as video; the
    # media type only changes how the web app plays it.
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_media_type_check")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_media_type_check "
        "CHECK (media_type IN ('pdf', 'video', 'audio'))"
    )
    # What the upload check recognised (audio/mpeg, video/webm...), so the file endpoint can
    # tell the browser the truth. NULL = a file stored before this migration: PDF or MP4.
    op.execute("ALTER TABLE documents ADD COLUMN mime_type text")


def downgrade() -> None:
    # Audio rows can't satisfy the old constraint; remove them rather than fail the downgrade.
    op.execute("DELETE FROM documents WHERE media_type = 'audio'")
    op.execute("ALTER TABLE documents DROP COLUMN mime_type")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_media_type_check")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_media_type_check "
        "CHECK (media_type IN ('pdf', 'video'))"
    )
