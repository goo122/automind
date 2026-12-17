"""Shadow cross-dimension index generation rebuild and verified switch-back worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.scope import ProjectScope
from app.core.db import ScopedUnitOfWork
from app.core.logging import get_logger
from app.core.storage import ObjectStorage
from app.ingestion.chunker import chunk_parsed_blocks
from app.ingestion.ocr import GatewayVisionOcrProvider, OcrProvider, OcrResult
from app.ingestion.parsers import IngestionError
from app.ingestion.subprocess_runner import parse_in_subprocess
from app.knowledge.protocols import ParsedBlock
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import ModelGatewayService
from app.model_gateway.protocols import ModelCall
from app.retrieval.tokenizer import format_search_document

logger = get_logger(__name__)


@dataclass(frozen=True)
class ClaimedRebuild:
    """Atomic rebuild claim payload from public.app_claim_next_rebuild."""

    rebuild_id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    source_generation_id: UUID
    target_generation_id: UUID
    action: str
    embedding_space_id: UUID
    embedding_dimension: int
    model_name: str
    tokenizer_version: str


def _vector_literal(vec: Any) -> str:
    return "[" + ",".join(f"{float(v):.6f}" for v in vec) + "]"


class RebuildWorker:
    """Executes shadow index rebuilds out-of-lock and atomically verifies before switch."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStorage,
        gateway: ModelGatewayService | None = None,
        ocr_provider: OcrProvider | GatewayVisionOcrProvider | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._gateway = gateway
        self._ocr_provider = ocr_provider

    async def _resolve_embedding_profile_id(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        space_id: UUID,
    ) -> UUID | None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            ai_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT mp.id
                        FROM public.project_ai_settings AS pai
                        JOIN public.model_profiles AS mp ON mp.id = pai.embedding_profile_id
                        WHERE pai.tenant_id = :tenant_id
                          AND pai.project_id = :project_id
                          AND mp.model_type = 'embedding'
                          AND mp.enabled = true
                          AND mp.embedding_space_id = :space_id
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id, "space_id": space_id},
                )
            ).mappings().first()
            if ai_row is not None:
                return UUID(str(ai_row["id"]))

            fallback_row = (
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
            return UUID(str(fallback_row["id"])) if fallback_row is not None else None

    async def process_next_rebuild(self, *, worker_id: str) -> bool:
        """Claim and execute one queued index rebuild or switch-back."""
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(text("SELECT * FROM public.app_claim_next_rebuild()"))
            ).mappings().first()

        if row is None:
            return False

        claim = ClaimedRebuild(
            rebuild_id=UUID(str(row["rebuild_id"])),
            tenant_id=UUID(str(row["tenant_id"])),
            project_id=UUID(str(row["project_id"])),
            kb_id=UUID(str(row["kb_id"])),
            source_generation_id=UUID(str(row["source_generation_id"])),
            target_generation_id=UUID(str(row["target_generation_id"])),
            action=str(row["action"]),
            embedding_space_id=UUID(str(row["embedding_space_id"])),
            embedding_dimension=int(row["embedding_dimension"]),
            model_name=str(row["model_name"]),
            tokenizer_version=str(row["tokenizer_version"]),
        )
        _ = worker_id

        try:
            for _round in range(5):
                missing_docs = await self._find_missing_active_versions(claim)
                for item in missing_docs:
                    await self._build_shadow_version(claim, item)

                switched = await self._verify_and_switch_atomically(claim)
                if switched:
                    return True

            await self._mark_failed(
                claim,
                error_code="REBUILD_COVERAGE_CONVERGENCE_TIMEOUT",
                error_message="Concurrent uploads continued modifying documents beyond max rounds",
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("rebuild_failed", rebuild_id=str(claim.rebuild_id))
            code = exc.code if isinstance(exc, IngestionError) else "REBUILD_FAILED"
            await self._mark_failed(
                claim,
                error_code=code,
                error_message=f"{type(exc).__name__}: {exc}"[:500],
            )
            return True

    async def _find_missing_active_versions(self, claim: ClaimedRebuild) -> list[Any]:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=claim.tenant_id,
            project_id=claim.project_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT d.id AS document_id, d.published_version_id AS version_id,
                               dv.storage_key, dv.storage_version_id, dv.filename,
                               dv.mime_type, dv.checksum_sha256
                        FROM public.documents AS d
                        JOIN public.document_versions AS dv ON dv.id = d.published_version_id
                        WHERE d.kb_id = :kb_id
                          AND d.status = 'active'
                          AND d.published_version_id IS NOT NULL
                          AND NOT EXISTS (
                              SELECT 1
                              FROM public.document_builds AS b
                              WHERE b.tenant_id = d.tenant_id
                                AND b.project_id = d.project_id
                                AND b.version_id = d.published_version_id
                                AND b.generation_id = :target_gen_id
                                AND b.is_selected = true
                                AND b.status IN ('ready', 'published')
                          )
                        ORDER BY d.id ASC
                        """
                    ),
                    {"kb_id": claim.kb_id, "target_gen_id": claim.target_generation_id},
                )
            ).mappings().all()
            return list(rows)

    async def _build_shadow_version(self, claim: ClaimedRebuild, item: Any) -> None:
        doc_id = UUID(str(item["document_id"]))
        version_id = UUID(str(item["version_id"]))
        stream = await self._storage.open_stream(
            str(item["storage_key"]), str(item["storage_version_id"])
        )
        raw_bytes = stream.read()
        if hashlib.sha256(raw_bytes).hexdigest() != str(item["checksum_sha256"]):
            raise IngestionError("CHECKSUM_MISMATCH", "Object SHA-256 verification failed")

        scope = ProjectScope(
            tenant_id=claim.tenant_id,
            project_id=claim.project_id,
            user_id=UUID("00000000-0000-0000-0000-000000000000"),
            permissions=frozenset({"worker:rebuild"}),
        )
        try:
            blocks = await parse_in_subprocess(
                filename=str(item["filename"]),
                mime_type=str(item["mime_type"]),
                raw_bytes=raw_bytes,
                timeout_seconds=30.0,
            )
        except IngestionError as exc:
            if exc.code != "SCANNED_PDF_UNSUPPORTED" or self._ocr_provider is None:
                raise
            if isinstance(self._ocr_provider, GatewayVisionOcrProvider):
                ocr_res: OcrResult = await self._ocr_provider.extract_pdf_bytes_async(
                    raw_bytes,
                    str(item["filename"]),
                    scope=scope,
                    request_id=f"rbocr-{claim.rebuild_id.hex[:12]}-{doc_id.hex[:12]}",
                    data_class="confidential",
                )
            else:
                ocr_res = await asyncio.to_thread(
                    self._ocr_provider.extract_pdf_bytes,
                    raw_bytes,
                    str(item["filename"]),
                )
            if ocr_res.truncated or ocr_res.effective_processed_pages < ocr_res.page_count:
                raise IngestionError(
                    "OCR_INCOMPLETE_PAGES",
                    (
                        f"Shadow rebuild skipped incomplete OCR "
                        f"({ocr_res.effective_processed_pages}/{ocr_res.page_count} pages)"
                    ),
                    retryable=False,
                ) from None
            if not ocr_res.text.strip():
                raise
            blocks = [
                ParsedBlock(
                    content=ocr_res.text.strip(),
                    page_start=1,
                    page_end=max(1, ocr_res.page_count),
                    section_path=f"OCR ({ocr_res.engine})",
                    is_table=False,
                )
            ]
        chunks = chunk_parsed_blocks(blocks)
        if not chunks:
            return
        profile_id = (
            await self._resolve_embedding_profile_id(
                tenant_id=claim.tenant_id,
                project_id=claim.project_id,
                space_id=claim.embedding_space_id,
            )
            if self._gateway is not None
            else None
        )
        if self._gateway is not None and profile_id is not None:
            vectors, _ = await self._gateway.embed_texts(
                scope=scope,
                profile_id=profile_id,
                request_id=f"rb-{claim.rebuild_id.hex[:16]}-{doc_id.hex[:16]}",
                call_seq=1,
                texts=[c.content for c in chunks],
                purpose="document",
                timeout_seconds=60.0,
            )
        else:
            embedder = FakeProvider(
                dimension=claim.embedding_dimension,
                mode="normal",
                model_revision=claim.model_name,
            )
            call = ModelCall(
                scope=scope,
                request_id=f"rebuild-{claim.rebuild_id}",
                call_seq=1,
                profile_id=claim.target_generation_id,
                timeout_seconds=30.0,
            )
            vectors = await embedder.embed(call, [c.content for c in chunks], purpose="document")

        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=claim.tenant_id,
            project_id=claim.project_id,
        ) as uow:
            # Verify document is still active & still serving this version before writing shadow
            doc_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT status, published_version_id
                        FROM public.documents
                        WHERE id = :doc_id
                        """
                    ),
                    {"doc_id": doc_id},
                )
            ).mappings().first()
            if (
                doc_row is None
                or str(doc_row["status"]) != "active"
                or doc_row["published_version_id"] != version_id
            ):
                return

            existing_selected = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id
                        FROM public.document_builds
                        WHERE version_id = :version_id
                          AND generation_id = :gen_id
                          AND is_selected = true
                          AND status IN ('ready', 'published')
                        """
                    ),
                    {"version_id": version_id, "gen_id": claim.target_generation_id},
                )
            ).scalar_one_or_none()
            if existing_selected is not None:
                return

            max_build_no = (
                await uow.session.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(build_no), 0)
                        FROM public.document_builds
                        WHERE version_id = :version_id AND generation_id = :gen_id
                        """
                    ),
                    {"version_id": version_id, "gen_id": claim.target_generation_id},
                )
            ).scalar_one()

            build_id = uuid4()
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.document_builds (
                        id, tenant_id, project_id, kb_id, document_id,
                        version_id, generation_id, build_no, status, is_selected,
                        chunk_count, started_at, finished_at
                    ) VALUES (
                        :id, :tenant_id, :project_id, :kb_id, :document_id,
                        :version_id, :generation_id, :build_no, 'ready', true,
                        :chunk_count, now(), now()
                    )
                    """
                ),
                {
                    "id": build_id,
                    "tenant_id": claim.tenant_id,
                    "project_id": claim.project_id,
                    "kb_id": claim.kb_id,
                    "document_id": doc_id,
                    "version_id": version_id,
                    "generation_id": claim.target_generation_id,
                    "build_no": int(max_build_no) + 1,
                    "chunk_count": len(chunks),
                },
            )
            for chunk, vec in zip(chunks, vectors, strict=True):
                search_doc = format_search_document(chunk.section_path, chunk.content)
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.document_chunks (
                            id, tenant_id, project_id, kb_id, document_id,
                            version_id, generation_id, build_id,
                            chunk_index, page_start, page_end, section_path,
                            content, token_count, content_tsv,
                            embedding, embedding_space_id, embedding_dimension
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :document_id,
                            :version_id, :generation_id, :build_id,
                            :chunk_index, :page_start, :page_end, :section_path,
                            :content, :token_count, to_tsvector('simple', :search_doc),
                            CAST(:embedding AS vector), :embedding_space_id, :embedding_dimension
                        )
                        """
                    ),
                    {
                        "id": uuid4(),
                        "tenant_id": claim.tenant_id,
                        "project_id": claim.project_id,
                        "kb_id": claim.kb_id,
                        "document_id": doc_id,
                        "version_id": version_id,
                        "generation_id": claim.target_generation_id,
                        "build_id": build_id,
                        "chunk_index": chunk.chunk_index,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "section_path": chunk.section_path,
                        "content": chunk.content,
                        "token_count": chunk.token_count,
                        "search_doc": search_doc,
                        "embedding": _vector_literal(vec),
                        "embedding_space_id": claim.embedding_space_id,
                        "embedding_dimension": claim.embedding_dimension,
                    },
                )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.index_rebuilds
                    SET built_docs = built_docs + 1,
                        updated_at = now()
                    WHERE id = :rebuild_id
                    """
                ),
                {"rebuild_id": claim.rebuild_id},
            )

    async def _verify_and_switch_atomically(self, claim: ClaimedRebuild) -> bool:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=claim.tenant_id,
            project_id=claim.project_id,
        ) as uow:
            # Lock order: knowledge_bases -> index_generations (by id) -> documents (by id)
            await uow.session.execute(
                text("SELECT id FROM public.knowledge_bases WHERE id = :kb_id FOR UPDATE"),
                {"kb_id": claim.kb_id},
            )
            await uow.session.execute(
                text(
                    """
                    SELECT id
                    FROM public.index_generations
                    WHERE kb_id = :kb_id
                    ORDER BY id ASC
                    FOR UPDATE
                    """
                ),
                {"kb_id": claim.kb_id},
            )
            active_docs = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, published_version_id
                        FROM public.documents
                        WHERE kb_id = :kb_id
                          AND status = 'active'
                          AND published_version_id IS NOT NULL
                        ORDER BY id ASC
                        FOR UPDATE
                        """
                    ),
                    {"kb_id": claim.kb_id},
                )
            ).mappings().all()

            ver_ids = [UUID(str(r["published_version_id"])) for r in active_docs]
            if ver_ids:
                ready_rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT version_id
                            FROM public.document_builds
                            WHERE generation_id = :gen_id
                              AND is_selected = true
                              AND status IN ('ready', 'published')
                              AND version_id = ANY(CAST(:ver_ids AS uuid[]))
                            """
                        ),
                        {"gen_id": claim.target_generation_id, "ver_ids": ver_ids},
                    )
                ).scalars().all()
                ready_set = {UUID(str(v)) for v in ready_rows}
                if len(ready_set) < len(ver_ids):
                    return False

            # All active published versions are 100% covered: switch active_generation_id
            await uow.session.execute(
                text(
                    """
                    UPDATE public.index_generations
                    SET status = CASE
                            WHEN id = :target_gen_id THEN 'active'
                            WHEN status = 'active' THEN 'retired'
                            ELSE status
                        END,
                        activated_at = CASE
                            WHEN id = :target_gen_id THEN COALESCE(activated_at, now())
                            ELSE activated_at
                        END,
                        watermark_at = CASE
                            WHEN id = :target_gen_id THEN now()
                            ELSE watermark_at
                        END
                    WHERE kb_id = :kb_id
                    """
                ),
                {"kb_id": claim.kb_id, "target_gen_id": claim.target_generation_id},
            )
            if ver_ids:
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_builds
                        SET status = 'published'
                        WHERE generation_id = :target_gen_id
                          AND is_selected = true
                          AND status = 'ready'
                          AND version_id = ANY(CAST(:ver_ids AS uuid[]))
                        """
                    ),
                    {"target_gen_id": claim.target_generation_id, "ver_ids": ver_ids},
                )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.knowledge_bases
                    SET active_generation_id = :target_gen_id,
                        revision = revision + 1,
                        updated_at = now()
                    WHERE id = :kb_id
                    """
                ),
                {"target_gen_id": claim.target_generation_id, "kb_id": claim.kb_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.index_rebuilds
                    SET status = 'succeeded',
                        total_docs = :total_docs,
                        built_docs = :total_docs,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = :rebuild_id
                    """
                ),
                {"total_docs": len(ver_ids), "rebuild_id": claim.rebuild_id},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tenant_id, :project_id, NULL, 'knowledge_base.generation_switched',
                        'index_rebuild', :rebuild_id, 'succeeded', :request_id,
                        CAST(:metadata_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": claim.tenant_id,
                    "project_id": claim.project_id,
                    "rebuild_id": claim.rebuild_id,
                    "request_id": f"rebuild-{claim.rebuild_id}",
                    "metadata_json": json.dumps(
                        {
                            "kb_id": str(claim.kb_id),
                            "action": claim.action,
                            "source_generation_id": str(claim.source_generation_id),
                            "target_generation_id": str(claim.target_generation_id),
                            "covered_docs": len(ver_ids),
                        }
                    ),
                },
            )
            return True

    async def _mark_failed(
        self,
        claim: ClaimedRebuild,
        *,
        error_code: str,
        error_message: str,
    ) -> None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=claim.tenant_id,
            project_id=claim.project_id,
        ) as uow:
            await uow.session.execute(
                text(
                    """
                    UPDATE public.index_rebuilds
                    SET status = 'failed',
                        error_code = :error_code,
                        error_message = :error_message,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = :rebuild_id
                    """
                ),
                {
                    "rebuild_id": claim.rebuild_id,
                    "error_code": error_code,
                    "error_message": error_message,
                },
            )
            if claim.action == "rebuild":
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.index_generations
                        SET status = 'failed'
                        WHERE id = :target_gen_id AND status = 'building'
                        """
                    ),
                    {"target_gen_id": claim.target_generation_id},
                )
