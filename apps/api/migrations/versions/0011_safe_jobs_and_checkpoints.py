"""job ownership and PDF ingest checkpoints (ADRs 0038-0039)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Which worker process is running the job. Lets a worker prove a job is still its own, and
    # lets the supervisor find the job of a child process that just died.
    op.execute("ALTER TABLE jobs ADD COLUMN locked_by text")
    # The progress of a PDF that is still being ingested. Deleted when the document is ready.
    # `settings` = how it is being parsed; saved progress made another way is thrown away.
    op.execute(
        """
        CREATE TABLE ingest_runs (
            document_id   bigint PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            settings      text   NOT NULL,
            fingerprints  text[] NOT NULL
        )
        """
    )
    # One row per finished batch of pages: its blocks as JSON, figures already described.
    op.execute(
        """
        CREATE TABLE ingest_slices (
            document_id  bigint  NOT NULL REFERENCES ingest_runs(document_id) ON DELETE CASCADE,
            first_page   integer NOT NULL CHECK (first_page >= 1),
            last_page    integer NOT NULL CHECK (last_page >= first_page),
            blocks       jsonb   NOT NULL,
            described    integer NOT NULL,
            vlm_failed   integer NOT NULL,
            PRIMARY KEY (document_id, first_page)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE ingest_slices")
    op.execute("DROP TABLE ingest_runs")
    op.execute("ALTER TABLE jobs DROP COLUMN locked_by")
