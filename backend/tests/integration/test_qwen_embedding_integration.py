"""Integration tests for DashScope Qwen text-embedding-v3 seed, HNSW index, and EXPLAIN plan."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import text

from app.cli.main import PROJECT_A1_ID, TENANT_A_ID, _seed_m1_fixtures, _seed_m3_fixtures
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.model_gateway.gateway import (
    QWEN_EMBED_V3_PROFILE_ID,
    QWEN_EMBED_V3_SPACE_ID,
    ModelGatewayService,
)
from app.retrieval.hybrid import HybridRetrievalService


async def test_qwen_embedding_seed_index_and_retrieval_plan() -> None:
    """Verify 0009/0010 seeded space, profile, tenant grant, HNSW index, and EXPLAIN plan."""
    await _seed_m1_fixtures()
    await _seed_m3_fixtures()
    settings = get_settings()
    migrator_engine = create_engine(settings.migrator_database_url)
    api_engine = create_engine(settings.database_url)
    api_factory = create_session_factory(api_engine)

    try:
        async with migrator_engine.connect() as conn:
            space_row = (
                await conn.execute(
                    text(
                        """
                        SELECT id, model_name, dimension, metric, status
                        FROM public.embedding_spaces
                        WHERE id = :sid
                        """
                    ),
                    {"sid": QWEN_EMBED_V3_SPACE_ID},
                )
            ).mappings().first()
            assert space_row is not None
            assert str(space_row["model_name"]) == "text-embedding-v3"
            assert int(space_row["dimension"]) == 1024
            assert str(space_row["status"]) == "active"

            prof_row = (
                await conn.execute(
                    text(
                        """
                        SELECT id, name, provider, model_revision, model_type,
                               credential_ref, embedding_dimension, embedding_space_id,
                               data_region, enabled
                        FROM public.model_profiles
                        WHERE id = :pid
                        """
                    ),
                    {"pid": QWEN_EMBED_V3_PROFILE_ID},
                )
            ).mappings().first()
            assert prof_row is not None
            assert str(prof_row["name"]) == "qwen-text-embedding-v3"
            assert str(prof_row["provider"]) == "qwen"
            assert str(prof_row["credential_ref"]) == "QWEN_API_KEY"
            assert int(prof_row["embedding_dimension"]) == 1024
            assert UUID(str(prof_row["embedding_space_id"])) == QWEN_EMBED_V3_SPACE_ID

            grant_row = (
                await conn.execute(
                    text(
                        """
                        SELECT allowed_regions, enabled
                        FROM public.tenant_model_grants
                        WHERE tenant_id = :tid AND profile_id = :pid
                        """
                    ),
                    {"tid": TENANT_A_ID, "pid": QWEN_EMBED_V3_PROFILE_ID},
                )
            ).mappings().first()
            assert grant_row is not None
            assert bool(grant_row["enabled"]) is True
            assert "cn-dashscope" in list(grant_row["allowed_regions"])

            idx_row = (
                await conn.execute(
                    text(
                        """
                        SELECT i.indisvalid
                        FROM pg_index AS i
                        JOIN pg_class AS c ON c.oid = i.indexrelid
                        JOIN pg_namespace AS n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relname = 'idx_chunks_hnsw_space_qwen_1024'
                        """
                    )
                )
            ).mappings().first()
            assert idx_row is not None and idx_row["indisvalid"] is True

        gateway = ModelGatewayService(api_factory, settings=settings)
        retrieval = HybridRetrievalService(session_factory=api_factory, gateway=gateway)
        plan_lines = await retrieval.explain_vector_query_plan(
            tenant_id=TENANT_A_ID,
            project_id=PROJECT_A1_ID,
            kb_id=UUID("01930000-0000-7000-8000-000000000501"),
            generation_id=uuid4(),
            space_id=QWEN_EMBED_V3_SPACE_ID,
            dimension=1024,
            force_index_scan=True,
        )
        plan_text = "\n".join(plan_lines)
        assert "idx_chunks_hnsw_space_qwen_1024" in plan_text
    finally:
        await api_engine.dispose()
        await migrator_engine.dispose()
