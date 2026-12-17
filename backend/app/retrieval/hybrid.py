"""Dual-path automotive hybrid retrieval (lexical + cross-dim vector + RRF + rerank)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.scope import ProjectScope
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.logging import get_logger
from app.model_gateway.gateway import ModelGatewayService
from app.retrieval.tokenizer import TOKENIZER_VERSION, build_tsquery_expression

logger = get_logger(__name__)

RRF_K = 60
BRANCH_TOP_K = 20

_SUPPORTED_INDEX_SPACES: dict[int, UUID] = {
    1024: UUID("01930000-0000-7000-8000-000000000901"),
    1536: UUID("01930000-0000-7000-8000-000000000902"),
    3072: UUID("01930000-0000-7000-8000-000000000903"),
}
QWEN_1024_SPACE_ID = UUID("01930000-0000-7000-8000-000000000911")


@dataclass(frozen=True)
class RetrievalFilters:
    """Snapshot metadata filters applied before fusion against published_version rows."""

    category: str | None = None
    tags: tuple[str, ...] = ()
    effective_at: datetime | None = None
    include_expired: bool = False


@dataclass(frozen=True)
class RetrievedEvidence:
    """Grounded evidence chunk enriched with immutable published_version metadata."""

    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    version_no: int
    display_name: str
    category: str
    tags: tuple[str, ...]
    effective_from: datetime | None
    effective_to: datetime | None
    section_path: str
    page_start: int | None
    page_end: int | None
    content: str
    rrf_score: float
    lexical_rank: int | None
    vector_rank: int | None
    citation_label: str = ""

    def format_header(self) -> str:
        """Render mandatory citation metadata header without truncation."""
        eff_from = self.effective_from.date().isoformat() if self.effective_from else "不限"
        eff_to = self.effective_to.date().isoformat() if self.effective_to else "长期"
        section = self.section_path or "全文"
        if self.page_start is not None and self.page_end is not None:
            page_str = (
                f"第{self.page_start}页"
                if self.page_start == self.page_end
                else f"第{self.page_start}-{self.page_end}页"
            )
        elif self.page_start is not None:
            page_str = f"第{self.page_start}页"
        else:
            page_str = "电子全文"
        return (
            f"[{self.citation_label}]"
            f"[{self.display_name} | v{self.version_no} | {self.category} | "
            f"{eff_from}~{eff_to} | {section} | {page_str}]"
        )


@dataclass(frozen=True)
class RetrievalResult:
    """Result returned by HybridRetrievalService including active generation watermark."""

    kb_id: UUID
    active_generation_id: UUID
    embedding_space_id: UUID
    embedding_dimension: int
    retrieval_config_hash: str
    evidences: list[RetrievedEvidence]
    degraded_mode: str | None
    published_versions_snapshot: dict[UUID, UUID]


def _vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def _build_snapshot_filter_clauses(
    *,
    filters: RetrievalFilters,
    effective_at: datetime | None,
) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if filters.category:
        clauses.append("dv.category = :filter_category")
        params["filter_category"] = filters.category
    if filters.tags:
        clauses.append("dv.tags && CAST(:filter_tags AS text[])")
        params["filter_tags"] = list(filters.tags)
    if not filters.include_expired and effective_at is not None:
        clauses.append(
            "(dv.effective_from IS NULL OR dv.effective_from <= :effective_at) "
            "AND (dv.effective_to IS NULL OR dv.effective_to >= :effective_at)"
        )
        params["effective_at"] = effective_at
    if not clauses:
        return "", params
    return " AND " + " AND ".join(clauses), params


def _build_vector_sql(
    *,
    dimension: int,
    space_id: UUID,
    filter_sql: str,
    exact: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Return whitelisted SQL matching exact partial expression HNSW index templates."""
    select_cols = """
        c.id AS chunk_id, c.document_id, c.version_id, dv.version_no,
        dv.display_name, dv.category, dv.tags, dv.effective_from, dv.effective_to,
        c.section_path, c.page_start, c.page_end, c.content
    """
    base_joins = f"""
        FROM public.document_chunks AS c
        JOIN public.document_builds AS b
          ON b.id = c.build_id
        JOIN public.documents AS d
          ON d.id = c.document_id
        JOIN public.document_versions AS dv
          ON dv.id = d.published_version_id
        WHERE c.tenant_id = :tenant_id
          AND c.project_id = :project_id
          AND c.kb_id = :kb_id
          AND c.generation_id = :generation_id
          AND c.version_id = d.published_version_id
          AND d.status = 'active'
          AND dv.status = 'published'
          AND b.generation_id = :generation_id
          AND b.is_selected = true
          {filter_sql}
    """

    if dimension == 1024 and space_id == _SUPPORTED_INDEX_SPACES[1024]:
        suffix = " + 0" if exact else ""
        sql = f"""
            SELECT {select_cols}
            {base_joins}
              AND c.embedding_space_id = '01930000-0000-7000-8000-000000000901'::uuid
              AND c.embedding_dimension = 1024
            ORDER BY (c.embedding::vector(1024) <=> CAST(:q_vec AS vector(1024))){suffix} ASC
            LIMIT :top_k
        """
        return sql, {}

    if dimension == 1024 and space_id == QWEN_1024_SPACE_ID:
        sql = f"""
            SELECT {select_cols}
            {base_joins}
              AND c.embedding_space_id = '01930000-0000-7000-8000-000000000911'::uuid
              AND c.embedding_dimension = 1024
            ORDER BY (c.embedding::vector(1024) <=> CAST(:q_vec AS vector(1024))) ASC
            LIMIT :top_k
        """
        return sql, {}

    if dimension == 1536 and space_id == _SUPPORTED_INDEX_SPACES[1536]:
        sql = f"""
            SELECT {select_cols}
            {base_joins}
              AND c.embedding_space_id = '01930000-0000-7000-8000-000000000902'::uuid
              AND c.embedding_dimension = 1536
            ORDER BY (c.embedding::vector(1536) <=> CAST(:q_vec AS vector(1536))) ASC
            LIMIT :top_k
        """
        return sql, {}

    if dimension == 3072 and space_id == _SUPPORTED_INDEX_SPACES[3072]:
        sql = f"""
            WITH ann AS (
                SELECT c.id AS chunk_id
                {base_joins}
                  AND c.embedding_space_id = '01930000-0000-7000-8000-000000000903'::uuid
                  AND c.embedding_dimension = 3072
                ORDER BY (c.embedding::halfvec(3072) <=> CAST(:q_vec AS halfvec(3072))) ASC
                LIMIT 40
            )
            SELECT {select_cols}
            FROM ann
            JOIN public.document_chunks AS c ON c.id = ann.chunk_id
            JOIN public.documents AS d ON d.id = c.document_id
            JOIN public.document_versions AS dv ON dv.id = d.published_version_id
            ORDER BY (c.embedding::vector(3072) <=> CAST(:q_vec AS vector(3072))) ASC
            LIMIT :top_k
        """
        return sql, {}

    # Exact sequential fallback for arbitrary custom spaces
    sql = f"""
        SELECT {select_cols}
        {base_joins}
          AND c.embedding_space_id = :space_id
          AND c.embedding_dimension = :dimension
        ORDER BY (c.embedding <=> CAST(:q_vec AS vector)) ASC
        LIMIT :top_k
    """
    return sql, {"space_id": space_id, "dimension": dimension}


class HybridRetrievalService:
    """Executes project-scoped automotive lexical + vector RRF retrieval and reranking."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: ModelGatewayService,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway

    async def _resolve_kb_generation_and_models(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
    ) -> tuple[UUID, UUID, int, UUID, UUID | None]:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            kb_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT kb.active_generation_id, ig.embedding_space_id, es.dimension,
                               es.model_name
                        FROM public.knowledge_bases AS kb
                        JOIN public.index_generations AS ig ON ig.id = kb.active_generation_id
                        JOIN public.embedding_spaces AS es ON es.id = ig.embedding_space_id
                        WHERE kb.id = :kb_id AND kb.status = 'active'
                        """
                    ),
                    {"kb_id": kb_id},
                )
            ).mappings().first()
            if kb_row is None or kb_row["active_generation_id"] is None:
                raise AppError(
                    status_code=404,
                    code="KB_NOT_FOUND",
                    message="Knowledge base not found or lacks active generation",
                )

            ai_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT embedding_profile_id, reranker_profile_id
                        FROM public.project_ai_settings
                        WHERE tenant_id = :tenant_id AND project_id = :project_id
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id},
                )
            ).mappings().first()

            embed_profile_id: UUID | None = (
                UUID(str(ai_row["embedding_profile_id"]))
                if ai_row and ai_row["embedding_profile_id"]
                else None
            )
            rerank_profile_id: UUID | None = (
                UUID(str(ai_row["reranker_profile_id"]))
                if ai_row and ai_row["reranker_profile_id"]
                else None
            )

            space_id = UUID(str(kb_row["embedding_space_id"]))
            # Match profile to KB's active embedding space dimension if project default differs
            prof_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id
                        FROM public.model_profiles
                        WHERE embedding_space_id = :space_id
                          AND model_type = 'embedding'
                          AND enabled = true
                        ORDER BY created_at ASC
                        LIMIT 1
                        """
                    ),
                    {"space_id": space_id},
                )
            ).mappings().first()
            if prof_row is not None and embed_profile_id is None:
                embed_profile_id = UUID(str(prof_row["id"]))
            elif prof_row is not None:
                # Ensure query embedding dimension matches active_generation space_id
                selected_dim_row = (
                    await uow.session.execute(
                        text(
                            "SELECT embedding_space_id FROM public.model_profiles WHERE id = :pid"
                        ),
                        {"pid": embed_profile_id},
                    )
                ).mappings().first()
                if (
                    selected_dim_row is None
                    or selected_dim_row["embedding_space_id"] != space_id
                ):
                    embed_profile_id = UUID(str(prof_row["id"]))

            if embed_profile_id is None:
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="No enabled embedding profile matches active generation space",
                )

        return (
            UUID(str(kb_row["active_generation_id"])),
            space_id,
            int(kb_row["dimension"]),
            embed_profile_id,
            rerank_profile_id,
        )

    async def retrieve(
        self,
        *,
        scope: ProjectScope,
        kb_id: UUID,
        query: str,
        request_id: str,
        call_seq_start: int = 1,
        filters: RetrievalFilters | None = None,
        top_k: int = 5,
        use_reranker: bool = True,
        reranker_profile_override: UUID | None = None,
    ) -> RetrievalResult:
        """Execute dual-path hybrid retrieval, RRF fusion, and optional reranking."""
        resolved_filters = filters or RetrievalFilters()
        effective_time = (
            resolved_filters.effective_at
            if resolved_filters.effective_at is not None
            else (None if resolved_filters.include_expired else datetime.now(UTC))
        )

        (
            generation_id,
            space_id,
            dimension,
            embed_profile_id,
            project_rerank_profile_id,
        ) = await self._resolve_kb_generation_and_models(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            kb_id=kb_id,
        )

        vectors, embed_rev = await self._gateway.embed_texts(
            scope=scope,
            profile_id=embed_profile_id,
            request_id=request_id,
            call_seq=call_seq_start,
            texts=[query],
            purpose="query",
        )
        q_vec_str = _vector_literal(vectors[0])

        filter_sql, filter_params = _build_snapshot_filter_clauses(
            filters=resolved_filters,
            effective_at=effective_time,
        )
        tsq = build_tsquery_expression(query)

        vec_sql, extra_vec_params = _build_vector_sql(
            dimension=dimension,
            space_id=space_id,
            filter_sql=filter_sql,
        )

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=scope.user_id,
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
        ) as uow:
            vec_params: dict[str, Any] = {
                "tenant_id": scope.tenant_id,
                "project_id": scope.project_id,
                "kb_id": kb_id,
                "generation_id": generation_id,
                "q_vec": q_vec_str,
                "top_k": BRANCH_TOP_K,
                **filter_params,
                **extra_vec_params,
            }
            # Correlated scope filters can make Postgres estimate only a few rows and
            # sort every vector. Prefer the indexed path for the standard 1024 space.
            prefer_index = dimension == 1024 and space_id == _SUPPORTED_INDEX_SPACES[1024]
            if prefer_index:
                await uow.session.execute(
                    text(
                        "SELECT set_config('enable_sort','off',true), set_config('jit','off',true),"
                        "set_config('hnsw.iterative_scan','strict_order',true)"
                    )
                )
            vec_rows = list((await uow.session.execute(text(vec_sql), vec_params)).mappings().all())
            if prefer_index:
                await uow.session.execute(text("SET LOCAL enable_sort = DEFAULT"))
                if len(vec_rows) < BRANCH_TOP_K:
                    # Filters can exhaust ANN candidates. Force exact distance ordering.
                    exact_sql, _ = _build_vector_sql(
                        dimension=dimension, space_id=space_id, filter_sql=filter_sql, exact=True
                    )
                    vec_rows = list(
                        (await uow.session.execute(text(exact_sql), vec_params)).mappings().all()
                    )

            lex_rows: list[Any] = []
            if tsq:
                # Evaluate the scoped text match once, independent of the number of
                # documents being published by concurrent ingestion jobs.
                lex_sql = f"""
                    WITH matched AS MATERIALIZED (
                        SELECT id, document_id, version_id, build_id, chunk_index,
                               ts_rank_cd(content_tsv, to_tsquery('simple', :tsq)) AS score
                        FROM public.document_chunks
                        WHERE tenant_id = :tenant_id
                          AND project_id = :project_id
                          AND kb_id = :kb_id
                          AND generation_id = :generation_id
                          AND content_tsv @@ to_tsquery('simple', :tsq)
                    )
                    SELECT c.id AS chunk_id, c.document_id, c.version_id, dv.version_no,
                           dv.display_name, dv.category, dv.tags,
                           dv.effective_from, dv.effective_to,
                           c.section_path, c.page_start, c.page_end, c.content
                    FROM matched AS m
                    JOIN public.document_chunks AS c ON c.id = m.id
                    JOIN public.document_builds AS b
                      ON b.id = m.build_id
                    JOIN public.documents AS d
                      ON d.id = m.document_id
                    JOIN public.document_versions AS dv
                      ON dv.id = d.published_version_id
                    WHERE m.version_id = d.published_version_id
                      AND d.status = 'active'
                      AND dv.status = 'published'
                      AND b.generation_id = :generation_id
                      AND b.is_selected = true
                      {filter_sql}
                    ORDER BY m.score DESC, m.chunk_index ASC
                    LIMIT :top_k
                """
                lex_params: dict[str, Any] = {
                    "tenant_id": scope.tenant_id,
                    "project_id": scope.project_id,
                    "kb_id": kb_id,
                    "generation_id": generation_id,
                    "tsq": tsq,
                    "top_k": BRANCH_TOP_K,
                    **filter_params,
                }
                lex_rows = list(
                    (await uow.session.execute(text(lex_sql), lex_params)).mappings().all()
                )

        # RRF fusion (k=60) deduplicating by chunk_id
        candidates: dict[UUID, dict[str, Any]] = {}
        for rank_idx, row in enumerate(lex_rows, start=1):
            cid = UUID(str(row["chunk_id"]))
            entry = candidates.setdefault(
                cid,
                {"row": row, "score": 0.0, "lex_rank": None, "vec_rank": None},
            )
            entry["lex_rank"] = rank_idx
            entry["score"] += 1.0 / (RRF_K + rank_idx)

        for rank_idx, row in enumerate(vec_rows, start=1):
            cid = UUID(str(row["chunk_id"]))
            entry = candidates.setdefault(
                cid,
                {"row": row, "score": 0.0, "lex_rank": None, "vec_rank": None},
            )
            entry["vec_rank"] = rank_idx
            entry["score"] += 1.0 / (RRF_K + rank_idx)

        fused = sorted(
            candidates.values(),
            key=lambda item: (-float(item["score"]), str(item["row"]["chunk_id"])),
        )

        evidences: list[RetrievedEvidence] = []
        for entry in fused[: max(top_k, 10)]:
            row = entry["row"]
            evidences.append(
                RetrievedEvidence(
                    chunk_id=UUID(str(row["chunk_id"])),
                    document_id=UUID(str(row["document_id"])),
                    version_id=UUID(str(row["version_id"])),
                    version_no=int(row["version_no"]),
                    display_name=str(row["display_name"]),
                    category=str(row["category"]),
                    tags=tuple(row["tags"] or []),
                    effective_from=row["effective_from"],
                    effective_to=row["effective_to"],
                    section_path=str(row["section_path"] or ""),
                    page_start=int(row["page_start"]) if row["page_start"] is not None else None,
                    page_end=int(row["page_end"]) if row["page_end"] is not None else None,
                    content=str(row["content"]),
                    rrf_score=round(float(entry["score"]), 6),
                    lexical_rank=entry["lex_rank"],
                    vector_rank=entry["vec_rank"],
                )
            )

        degraded_mode: str | None = None
        rerank_id = (
            reranker_profile_override
            if reranker_profile_override is not None
            else project_rerank_profile_id
        )
        if use_reranker and rerank_id is not None and len(evidences) > 1:
            try:
                ordered_indices, _ = await self._gateway.rank_passages(
                    scope=scope,
                    profile_id=rerank_id,
                    request_id=request_id,
                    call_seq=call_seq_start + 1,
                    query=query,
                    passages=[ev.content for ev in evidences],
                )
                seen_idx: set[int] = set()
                reordered: list[RetrievedEvidence] = []
                for idx in ordered_indices:
                    if 0 <= idx < len(evidences) and idx not in seen_idx:
                        seen_idx.add(idx)
                        reordered.append(evidences[idx])
                for idx, ev in enumerate(evidences):
                    if idx not in seen_idx:
                        reordered.append(ev)
                evidences = reordered
            except AppError as exc:
                if exc.code == "QUOTA_EXCEEDED" or exc.code == "OUTBOUND_POLICY_DENIED":
                    raise
                degraded_mode = "reranker_fallback_rrf"
                logger.warning(
                    "retrieval_rerank_fallback",
                    request_id=request_id,
                    error_code=exc.code,
                    candidate_count=len(evidences),
                )

        final_evidences: list[RetrievedEvidence] = []
        version_snapshot: dict[UUID, UUID] = {}
        for pos, ev in enumerate(evidences[:top_k], start=1):
            version_snapshot[ev.document_id] = ev.version_id
            final_evidences.append(
                RetrievedEvidence(
                    chunk_id=ev.chunk_id,
                    document_id=ev.document_id,
                    version_id=ev.version_id,
                    version_no=ev.version_no,
                    display_name=ev.display_name,
                    category=ev.category,
                    tags=ev.tags,
                    effective_from=ev.effective_from,
                    effective_to=ev.effective_to,
                    section_path=ev.section_path,
                    page_start=ev.page_start,
                    page_end=ev.page_end,
                    content=ev.content,
                    rrf_score=ev.rrf_score,
                    lexical_rank=ev.lexical_rank,
                    vector_rank=ev.vector_rank,
                    citation_label=f"E{pos}",
                )
            )

        cfg_hash = hashlib.sha256(
            json.dumps(
                {
                    "tokenizer": TOKENIZER_VERSION,
                    "embed_rev": embed_rev,
                    "space_id": str(space_id),
                    "dim": dimension,
                    "rrf_k": RRF_K,
                    "lexical_plan": "scoped_matches_v2",
                    "vector_plan": "iterative_exact_fallback" if prefer_index else "default",
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()[:16]

        logger.info(
            "retrieval_completed",
            request_id=request_id,
            generation_id=str(generation_id),
            tokenizer_version=TOKENIZER_VERSION,
            embed_revision=embed_rev,
            lex_hits=len(lex_rows),
            vec_hits=len(vec_rows),
            returned_hits=len(final_evidences),
            degraded_mode=degraded_mode,
        )

        return RetrievalResult(
            kb_id=kb_id,
            active_generation_id=generation_id,
            embedding_space_id=space_id,
            embedding_dimension=dimension,
            retrieval_config_hash=cfg_hash,
            evidences=final_evidences,
            degraded_mode=degraded_mode,
            published_versions_snapshot=version_snapshot,
        )

    async def explain_vector_query_plan(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        generation_id: UUID,
        space_id: UUID,
        dimension: int,
        force_index_scan: bool = True,
    ) -> list[str]:
        """Execute EXPLAIN (ANALYZE, BUFFERS) via asyncpg for cross-dim index verification."""
        zero_vec = _vector_literal([0.1] + [0.0] * (dimension - 1))
        sql, extra = _build_vector_sql(dimension=dimension, space_id=space_id, filter_sql="")
        explain_sql = f"EXPLAIN (ANALYZE, BUFFERS) {sql}"
        params: dict[str, Any] = {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "kb_id": kb_id,
            "generation_id": generation_id,
            "q_vec": zero_vec,
            "top_k": BRANCH_TOP_K,
            **extra,
        }
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            if force_index_scan:
                await uow.session.execute(text("SET LOCAL enable_seqscan = off"))
                await uow.session.execute(text("SET LOCAL enable_sort = off"))
            rows = (await uow.session.execute(text(explain_sql), params)).scalars().all()
        return [str(line) for line in rows]
