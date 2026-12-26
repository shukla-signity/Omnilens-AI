"""document versions and per-page fingerprints (P3.5 step 7, ADRs 0035-0036)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A version points at the version it replaces. Deleting that older version must not
    # delete the newer one, so the link just becomes NULL (the chain is cut, nothing lost).
    op.execute(
        """
        ALTER TABLE documents
            ADD COLUMN version_of bigint REFERENCES documents(id) ON DELETE SET NULL,
            ADD COLUMN version    integer NOT NULL DEFAULT 1 CHECK (version >= 1)
        """
    )
    # "Is this the newest version?" = no row has version_of = my id: one index answers it.
    op.execute("CREATE INDEX documents_version_of_idx ON documents (version_of)")
    # One row per page of every PDF ingested from now on. `fingerprint` says what is on the
    # page; `heading_after` is the section in force at its end, the seed for a changed page
    # that follows it in a later version.
    op.execute(
        """
        CREATE TABLE pages (
            document_id    bigint  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number    integer NOT NULL CHECK (page_number >= 1),
            fingerprint    text    NOT NULL,
            heading_after  text,
            PRIMARY KEY (document_id, page_number)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE pages")
    op.execute("ALTER TABLE documents DROP COLUMN version, DROP COLUMN version_of")
