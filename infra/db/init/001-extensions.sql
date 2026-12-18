-- Runs once, when the database volume is first created.
-- pgvector: adds the `vector` column type and distance operators (<->, <=>, <#>).
CREATE EXTENSION IF NOT EXISTS vector;
