"""Non-transactional concurrent partial HNSW index for Qwen text-embedding-v3 (1024d).

Revision ID: 0010_qwen_embed_hnsw_idx
Revises: 0009_qwen_embedding_v3
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0010_qwen_embed_hnsw_idx"
down_revision: str | Sequence[str] | None = "0009_qwen_embedding_v3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX_NAME = "idx_chunks_hnsw_space_qwen_1024"
_INDEX_DDL = """
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_chunks_hnsw_space_qwen_1024
    ON public.document_chunks
    USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
    WHERE embedding_space_id = '01930000-0000-7000-8000-000000000911'::uuid
      AND embedding_dimension = 1024;
"""


def upgrade() -> None:
    """Create concurrent partial expression HNSW index and assert pg_index.indisvalid."""
    conn = op.get_bind()
    with op.get_context().autocommit_block():
        op.execute(_INDEX_DDL)
        row = conn.execute(
            text(
                """
                SELECT i.indisvalid
                FROM pg_index AS i
                JOIN pg_class AS c ON c.oid = i.indexrelid
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = :idx_name
                """
            ),
            {"idx_name": _INDEX_NAME},
        ).mappings().first()
        if row is None or row["indisvalid"] is not True:
            raise RuntimeError(f"Concurrent index '{_INDEX_NAME}' failed indisvalid verification")


def downgrade() -> None:
    """Drop concurrent Qwen 1024d partial HNSW index cleanly."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS public.{_INDEX_NAME};")
