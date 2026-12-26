"""multimodal chunks, document status and a jobs table

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- documents: now PDFs *and* videos, and ingestion happens in the background ---
    op.execute(
        """
        ALTER TABLE documents
            ADD COLUMN media_type text NOT NULL DEFAULT 'pdf'
                CHECK (media_type IN ('pdf', 'video')),
            -- queued -> processing -> ready | failed. Existing P1 rows are already done.
            ADD COLUMN status text NOT NULL DEFAULT 'ready'
                CHECK (status IN ('queued', 'processing', 'ready', 'failed')),
            ADD COLUMN error text,
            ADD COLUMN duration_s double precision,          -- videos only
            ALTER COLUMN page_count DROP NOT NULL            -- a video has no pages
        """
    )
    # New uploads start as 'queued'; the default 'ready' only exists to backfill P1 rows.
    op.execute("ALTER TABLE documents ALTER COLUMN status SET DEFAULT 'queued'")

    # --- chunks: text is no longer the only kind of chunk ---
    op.execute(
        """
        ALTER TABLE chunks
            ADD COLUMN kind text NOT NULL DEFAULT 'text'
                CHECK (kind IN ('text', 'table', 'figure', 'transcript')),
            -- Region on the page, as fractions of page width/height (0..1, origin top-left):
            -- {"l": 0.1, "t": 0.2, "r": 0.9, "b": 0.35}. Fractions survive any zoom level.
            ADD COLUMN bbox jsonb,
            ADD COLUMN start_s double precision,             -- transcript chunks: seconds
            ADD COLUMN end_s double precision,
            ALTER COLUMN page_number DROP NOT NULL,          -- transcript chunks have no page
            -- Every chunk must be locatable: on a page, or at a time.
            ADD CONSTRAINT chunks_has_location
                CHECK (page_number IS NOT NULL OR start_s IS NOT NULL),
            ADD CONSTRAINT chunks_time_order
                CHECK (end_s IS NULL OR (start_s IS NOT NULL AND end_s >= start_s))
        """
    )

    # --- jobs: the queue (ADR 0021) ---
    op.execute(
        """
        CREATE TABLE jobs (
            id           bigserial PRIMARY KEY,
            kind         text        NOT NULL,                -- 'ingest_pdf' | 'ingest_video'
            payload      jsonb       NOT NULL DEFAULT '{}',   -- e.g. {"document_id": 7}
            status       text        NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed')),
            attempts     integer     NOT NULL DEFAULT 0,
            max_attempts integer     NOT NULL DEFAULT 3,
            run_at       timestamptz NOT NULL DEFAULT now(),  -- not before this time (backoff)
            locked_at    timestamptz,                         -- set when a worker claims it
            error        text,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # Partial index: only waiting jobs are indexed, so the claim query stays fast
    # no matter how many finished jobs pile up.
    op.execute("CREATE INDEX jobs_claim_idx ON jobs (run_at, id) WHERE status = 'queued'")


def downgrade() -> None:
    op.execute("DROP TABLE jobs")
    op.execute(
        """
        ALTER TABLE chunks
            DROP CONSTRAINT chunks_time_order,
            DROP CONSTRAINT chunks_has_location,
            DROP COLUMN end_s,
            DROP COLUMN start_s,
            DROP COLUMN bbox,
            DROP COLUMN kind
        """
    )
    op.execute("DELETE FROM chunks WHERE page_number IS NULL")
    op.execute("ALTER TABLE chunks ALTER COLUMN page_number SET NOT NULL")
    op.execute("DELETE FROM documents WHERE page_count IS NULL")
    op.execute(
        """
        ALTER TABLE documents
            ALTER COLUMN page_count SET NOT NULL,
            DROP COLUMN duration_s,
            DROP COLUMN error,
            DROP COLUMN status,
            DROP COLUMN media_type
        """
    )
