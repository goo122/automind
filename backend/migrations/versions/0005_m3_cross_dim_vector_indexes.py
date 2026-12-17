"""M3 non-transactional concurrent cross-dimension vector HNSW indexes with indisvalid check.

Revision ID: 0005_m3_cross_dim_vector_indexes
Revises: 0004_m3_models_budgets_qa_and_crossdim
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0005_m3_crossdim_indexes"
down_revision: str | Sequence[str] | None = "0004_m3_models_budgets_qa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES: tuple[tuple[str, str], ...] = (
    (
        "idx_chunks_hnsw_space_1024",
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_chunks_hnsw_space_1024
            ON public.document_chunks
            USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
            WHERE embedding_space_id = '01930000-0000-7000-8000-000000000901'::uuid
              AND embedding_dimension = 1024;
        """,
    ),
    (
        "idx_chunks_hnsw_space_1536",
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_chunks_hnsw_space_1536
            ON public.document_chunks
            USING hnsw ((embedding::vector(1536)) vector_cosine_ops)
            WHERE embedding_space_id = '01930000-0000-7000-8000-000000000902'::uuid
              AND embedding_dimension = 1536;
        """,
    ),
    (
        "idx_chunks_halfvec_space_3072",
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_chunks_halfvec_space_3072
            ON public.document_chunks
            USING hnsw ((embedding::halfvec(3072)) halfvec_cosine_ops)
            WHERE embedding_space_id = '01930000-0000-7000-8000-000000000903'::uuid
              AND embedding_dimension = 3072;
        """,
    ),
)


def upgrade() -> None:
    """Create concurrent partial expression HNSW indexes and assert pg_index.indisvalid."""
    conn = op.get_bind()
    with op.get_context().autocommit_block():
        for idx_name, ddl in _INDEXES:
            op.execute(ddl)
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
                {"idx_name": idx_name},
            ).mappings().first()
            if row is None or row["indisvalid"] is not True:
                raise RuntimeError(f"Concurrent index '{idx_name}' failed indisvalid verification")


def downgrade() -> None:
    """Drop concurrent cross-dimension vector indexes cleanly."""
    with op.get_context().autocommit_block():
        for idx_name, _ in reversed(_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS public.{idx_name};")
