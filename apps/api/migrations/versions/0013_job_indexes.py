"""indexes for the job queries that had none

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The stuck-job check runs on every poll and looks only at running jobs (a handful).
    op.execute("CREATE INDEX jobs_running_idx ON jobs (locked_at) WHERE status = 'running'")
    # Deleting a document removes its queued jobs, found through the JSON payload. The
    # expression must be written exactly as the query writes it, or the index is not used.
    op.execute(
        "CREATE INDEX jobs_queued_document_idx ON jobs (((payload->>'document_id')::bigint)) "
        "WHERE status = 'queued'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX jobs_queued_document_idx")
    op.execute("DROP INDEX jobs_running_idx")
