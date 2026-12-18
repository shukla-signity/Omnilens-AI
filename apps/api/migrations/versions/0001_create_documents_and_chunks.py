"""create documents and chunks

Revision ID: 0001
Revises:
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# bge-small-en-v1.5 produces 384-dimensional vectors (ADR 0014).
# Changing the embedding model means a new migration and re-embedding every chunk.
EMBEDDING_DIM = 384


def upgrade() -> None:
    # Adds the `vector` type and distance operators. IF NOT EXISTS because the Compose
    # init script (infra/db/init/001-extensions.sql) may already have created it.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute(
        """
        CREATE TABLE documents (
            id          bigserial PRIMARY KEY,
            filename    text        NOT NULL,
            sha256      text        NOT NULL UNIQUE,   -- same file uploaded twice = one row
            page_count  integer     NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        f"""
        CREATE TABLE chunks (
            id           bigserial PRIMARY KEY,
            document_id  bigint  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number  integer NOT NULL,             -- 1-based, shown in [page N] citations
            chunk_index  integer NOT NULL,             -- order within the document
            content      text    NOT NULL,
            embedding    vector({EMBEDDING_DIM}) NOT NULL,
            UNIQUE (document_id, chunk_index)
        )
        """
    )
    # Filtering by document and page happens often (retrieval scoped to one document).
    op.execute("CREATE INDEX chunks_document_page_idx ON chunks (document_id, page_number)")

    # HNSW approximate nearest-neighbour index for cosine distance (ADR 0019).
    # m = max connections per node, ef_construction = search width while building.
    # These are pgvector's defaults, written out so they are visible and tunable.
    op.execute(
        """
        CREATE INDEX chunks_embedding_hnsw_idx
        ON chunks USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE chunks")
    op.execute("DROP TABLE documents")
    # The vector extension is left installed: other objects may use it.
