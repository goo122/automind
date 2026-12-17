"""Asynchronous document ingestion worker with heartbeat leases, fencing, and atomic publish."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.scope import ProjectScope
from app.core.db import ScopedUnitOfWork
from app.core.logging import get_logger
from app.core.storage import ObjectStorage
from app.ingestion.chunker import ChunkCandidate, chunk_parsed_blocks
from app.ingestion.ocr import GatewayVisionOcrProvider, OcrProvider, OcrResult
from app.ingestion.parsers import (
    ChecksumMismatchError,
    IngestionError,
    MalwareDetectedError,
)
from app.ingestion.subprocess_runner import parse_in_subprocess
from app.knowledge.protocols import MalwareScanner, ParsedBlock
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import ModelGatewayService
from app.model_gateway.protocols import EmbeddingModel, ModelCall
from app.retrieval.tokenizer import format_search_document

logger = get_logger(__name__)


class _LeaseFenceLostError(Exception):
    """Raised internally when a stale worker fails the DB lease epoch/expiry fence."""


@dataclass(frozen=True)
class ClaimedJob:
    """Atomic job claim payload returned by public.app_claim_next_job."""

    job_id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    document_id: UUID
    version_id: UUID
    generation_id: UUID
    build_id: UUID
    job_type: str
    attempt: int
    max_attempts: int
    lease_epoch: int
    storage_key: str
    storage_version_id: str
    filename: str
    mime_type: str
    size_bytes: int
    checksum_sha256: str
    chunking_profile: str
    model_name: str
    dimension: int


def _is_retryable_db_conflict(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", exc)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(exc, "sqlstate", None)
    return sqlstate in ("40P01", "40001")


def _vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{val:.6f}" for val in vec) + "]"


class IngestionWorker:
    """Executes claimed document ingestion jobs with bounded retries and fenced commits."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStorage,
        malware_scanner: MalwareScanner,
        embedding_model: EmbeddingModel,
        chunk_target_tokens: int = 600,
        chunk_max_tokens: int = 800,
        chunk_overlap_tokens: int = 100,
        parse_timeout_seconds: float = 30.0,
        max_memory_mb: int = 512,
        custom_parser: Callable[[str, str], Sequence[ParsedBlock]] | None = None,
        gateway: ModelGatewayService | None = None,
        embedding_profile_id: UUID | None = None,
        ocr_provider: OcrProvider | GatewayVisionOcrProvider | None = None,
        ocr_min_confidence: float = 0.85,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._scanner = malware_scanner
        self._embedding_model = embedding_model
        self._chunk_target_tokens = chunk_target_tokens
        self._chunk_max_tokens = chunk_max_tokens
        self._chunk_overlap_tokens = chunk_overlap_tokens
        self._parse_timeout_seconds = parse_timeout_seconds
        self._max_memory_mb = max_memory_mb
        self._custom_parser = custom_parser
        self._gateway = gateway
        self._embedding_profile_id = embedding_profile_id
        self._ocr_provider = ocr_provider
        self._ocr_min_confidence = ocr_min_confidence

    async def claim_next_job(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> ClaimedJob | None:
        """Atomically claim next queued or expired-lease job via SECURITY DEFINER function."""
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    text("SELECT * FROM public.app_claim_next_job(:worker_id, :lease_seconds)"),
                    {"worker_id": worker_id, "lease_seconds": lease_seconds},
                )
            ).mappings().first()
        if row is None:
            return None
        return ClaimedJob(
            job_id=UUID(str(row["job_id"])),
            tenant_id=UUID(str(row["tenant_id"])),
            project_id=UUID(str(row["project_id"])),
            kb_id=UUID(str(row["kb_id"])),
            document_id=UUID(str(row["document_id"])),
            version_id=UUID(str(row["version_id"])),
            generation_id=UUID(str(row["generation_id"])),
            build_id=UUID(str(row["build_id"])),
            job_type=str(row["job_type"]),
            attempt=int(row["attempt"]),
            max_attempts=int(row["max_attempts"]),
            lease_epoch=int(row["lease_epoch"]),
            storage_key=str(row["storage_key"]),
            storage_version_id=str(row["storage_version_id"]),
            filename=str(row["filename"]),
            mime_type=str(row["mime_type"]),
            size_bytes=int(row["size_bytes"]),
            checksum_sha256=str(row["checksum_sha256"]),
            chunking_profile=str(row["chunking_profile"]),
            model_name=str(row["model_name"]),
            dimension=int(row["dimension"]),
        )

    async def renew_lease(
        self,
        *,
        job_id: UUID,
        lease_epoch: int,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> bool:
        """Renew active job lease; returns False when fencing epoch no longer matches."""
        async with self._session_factory() as session, session.begin():
            ok = (
                await session.execute(
                    text(
                        "SELECT public.app_renew_job_lease("
                        ":job_id, :lease_epoch, :worker_id, :lease_seconds)"
                    ),
                    {
                        "job_id": job_id,
                        "lease_epoch": lease_epoch,
                        "worker_id": worker_id,
                        "lease_seconds": lease_seconds,
                    },
                )
            ).scalar_one()
        return bool(ok)

    async def process_next_job(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        heartbeat_interval: float = 30.0,
    ) -> bool:
        """Claim and execute at most one ingestion job. Returns True if a job was claimed."""
        claimed = await self.claim_next_job(worker_id=worker_id, lease_seconds=lease_seconds)
        if claimed is None:
            return False
        await self.execute_claimed_job(
            claimed,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            heartbeat_interval=heartbeat_interval,
        )
        return True

    async def _resolve_embedding_profile_id(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        generation_id: UUID,
    ) -> UUID | None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            gen_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT embedding_space_id
                        FROM public.index_generations
                        WHERE id = :generation_id
                        """
                    ),
                    {"generation_id": generation_id},
                )
            ).mappings().first()
            if gen_row is None:
                return None
            space_id = UUID(str(gen_row["embedding_space_id"]))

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

    async def execute_claimed_job(
        self,
        job: ClaimedJob,
        *,
        worker_id: str,
        lease_seconds: int = 60,
        heartbeat_interval: float = 30.0,
    ) -> None:
        """Run scan, subprocess parse, chunk, embed, and fenced atomic publish for a claimed job."""
        stop_heartbeat = asyncio.Event()
        lease_lost = asyncio.Event()

        async def _heartbeat() -> None:
            while not stop_heartbeat.is_set():
                try:
                    await asyncio.wait_for(stop_heartbeat.wait(), timeout=heartbeat_interval)
                except TimeoutError:
                    ok = await self.renew_lease(
                        job_id=job.job_id,
                        lease_epoch=job.lease_epoch,
                        worker_id=worker_id,
                        lease_seconds=lease_seconds,
                    )
                    if not ok:
                        lease_lost.set()
                        return

        hb_task = asyncio.create_task(_heartbeat())
        scan_status = "pending"
        try:
            stream = await self._storage.open_stream(job.storage_key, job.storage_version_id)
            raw_bytes = stream.read()
            actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            if actual_sha256 != job.checksum_sha256:
                raise ChecksumMismatchError(
                    f"SHA-256 mismatch for {job.storage_key}@{job.storage_version_id}"
                )

            scan_verdict = await self._scanner.scan_object(job.storage_key, job.storage_version_id)
            if scan_verdict == "infected":
                scan_status = "infected"
                raise MalwareDetectedError()
            if scan_verdict == "unavailable":
                raise IngestionError(
                    "SCANNER_UNAVAILABLE",
                    "Malware scanner temporarily unavailable",
                    retryable=True,
                )
            scan_status = "clean"

            if lease_lost.is_set():
                raise _LeaseFenceLostError()

            scope = ProjectScope(
                tenant_id=job.tenant_id,
                project_id=job.project_id,
                user_id=UUID("00000000-0000-0000-0000-000000000000"),
                permissions=frozenset({"worker:ingest"}),
            )
            try:
                blocks = await parse_in_subprocess(
                    filename=job.filename,
                    mime_type=job.mime_type,
                    raw_bytes=raw_bytes,
                    timeout_seconds=self._parse_timeout_seconds,
                    max_memory_mb=self._max_memory_mb,
                    custom_parser=self._custom_parser,
                )
            except IngestionError as exc:
                if exc.code != "SCANNED_PDF_UNSUPPORTED" or self._ocr_provider is None:
                    raise
                if isinstance(self._ocr_provider, GatewayVisionOcrProvider):
                    ocr_res: OcrResult = await self._ocr_provider.extract_pdf_bytes_async(
                        raw_bytes,
                        job.filename,
                        scope=scope,
                        request_id=f"ocr-{job.job_id.hex[:24]}-a{job.attempt}",
                        data_class="confidential",
                    )
                else:
                    ocr_res = await asyncio.to_thread(
                        self._ocr_provider.extract_pdf_bytes,
                        raw_bytes,
                        job.filename,
                    )
                is_complete = (
                    not ocr_res.truncated
                    and ocr_res.effective_processed_pages >= ocr_res.page_count
                )
                if (
                    is_complete
                    and ocr_res.confidence >= self._ocr_min_confidence
                    and ocr_res.text.strip()
                ):
                    blocks = [
                        ParsedBlock(
                            content=ocr_res.text.strip(),
                            page_start=1,
                            page_end=max(1, ocr_res.page_count),
                            section_path=f"OCR ({ocr_res.engine})",
                            is_table=False,
                        )
                    ]
                else:
                    await self._enqueue_ocr_review(job=job, ocr_res=ocr_res)
                    detail = (
                        (
                            f"OCR truncated ({ocr_res.effective_processed_pages}/"
                            f"{ocr_res.page_count} pages)"
                        )
                        if not is_complete
                        else (
                            f"OCR confidence {ocr_res.confidence:.2f} below threshold "
                            f"{self._ocr_min_confidence:.2f}"
                        )
                    )
                    raise IngestionError(
                        "OCR_REVIEW_REQUIRED",
                        f"{detail}; queued for human review",
                        retryable=False,
                    ) from None
            chunks = chunk_parsed_blocks(
                blocks,
                target_tokens=self._chunk_target_tokens,
                max_tokens=self._chunk_max_tokens,
                overlap_tokens=self._chunk_overlap_tokens,
            )
            if not chunks:
                raise IngestionError(
                    "EMPTY_DOCUMENT",
                    "No non-empty chunks produced from parsed document",
                    retryable=False,
                )

            call = ModelCall(
                scope=scope,
                request_id=f"job-{job.job_id}",
                call_seq=job.attempt,
                profile_id=job.generation_id,
                timeout_seconds=30.0,
            )
            chunk_texts = [c.content for c in chunks]
            target_profile_id = self._embedding_profile_id
            if target_profile_id is None and self._gateway is not None:
                target_profile_id = await self._resolve_embedding_profile_id(
                    tenant_id=job.tenant_id,
                    project_id=job.project_id,
                    generation_id=job.generation_id,
                )
            if self._gateway is not None and target_profile_id is not None:
                vectors, _ = await self._gateway.embed_texts(
                    scope=scope,
                    profile_id=target_profile_id,
                    request_id=f"job-{job.job_id}",
                    call_seq=job.attempt,
                    texts=chunk_texts,
                    purpose="document",
                    timeout_seconds=60.0,
                )
            elif (
                isinstance(self._embedding_model, FakeProvider)
                and self._embedding_model._dimension != job.dimension
            ):
                dim_provider = FakeProvider(
                    dimension=job.dimension,
                    mode=self._embedding_model._mode,
                    model_revision=job.model_name,
                )
                vectors = await dim_provider.embed(call, chunk_texts, purpose="document")
            else:
                vectors = await self._embedding_model.embed(
                    call,
                    chunk_texts,
                    purpose="document",
                )
            if len(vectors) != len(chunks):
                raise IngestionError(
                    "EMBEDDING_COUNT_MISMATCH",
                    "Embedding count did not match chunk count",
                    retryable=True,
                )

            if lease_lost.is_set():
                raise _LeaseFenceLostError()

            await self._commit_chunks_and_publish(
                job=job,
                chunks=chunks,
                vectors=vectors,
                scan_status=scan_status,
            )
        except _LeaseFenceLostError:
            logger.warning(
                "ingestion_lease_fence_lost",
                job_id=str(job.job_id),
                lease_epoch=job.lease_epoch,
                worker_id=worker_id,
            )
        except IngestionError as exc:
            await self._record_job_failure(
                job=job,
                error_code=exc.code,
                error_message=exc.message,
                retryable=exc.retryable,
                scan_status=scan_status,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("ingestion_unexpected_failure", job_id=str(job.job_id))
            await self._record_job_failure(
                job=job,
                error_code="INTERNAL_WORKER_ERROR",
                error_message=str(exc)[:400],
                retryable=True,
                scan_status=scan_status,
            )
        finally:
            stop_heartbeat.set()
            hb_task.cancel()
            await asyncio.gather(hb_task, return_exceptions=True)

    async def _enqueue_ocr_review(self, *, job: ClaimedJob, ocr_res: OcrResult) -> None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=job.tenant_id,
            project_id=job.project_id,
        ) as uow:
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.ocr_review_tasks (
                        tenant_id, project_id, kb_id, document_id, version_id, job_id,
                        engine, confidence, status, extracted_text, page_count, processed_pages
                    ) VALUES (
                        :tid, :pid, :kb_id, :doc_id, :ver_id, :job_id,
                        :engine, :confidence, 'pending_review', :extracted_text,
                        :page_count, :processed_pages
                    )
                    """
                ),
                {
                    "tid": job.tenant_id,
                    "pid": job.project_id,
                    "kb_id": job.kb_id,
                    "doc_id": job.document_id,
                    "ver_id": job.version_id,
                    "job_id": job.job_id,
                    "engine": ocr_res.engine,
                    "confidence": round(ocr_res.confidence, 4),
                    "extracted_text": ocr_res.text,
                    "page_count": max(1, ocr_res.page_count),
                    "processed_pages": max(0, ocr_res.effective_processed_pages),
                },
            )

    async def _commit_chunks_and_publish(
        self,
        *,
        job: ClaimedJob,
        chunks: list[ChunkCandidate],
        vectors: Sequence[Sequence[float]],
        scan_status: str,
    ) -> None:
        max_db_retries = 3
        for attempt_idx in range(max_db_retries):
            try:
                await self._commit_chunks_and_publish_once(
                    job=job,
                    chunks=chunks,
                    vectors=vectors,
                    scan_status=scan_status,
                )
                return
            except Exception as exc:
                if _is_retryable_db_conflict(exc) and attempt_idx + 1 < max_db_retries:
                    await asyncio.sleep(0.05 * (attempt_idx + 1))
                    continue
                raise

    async def _commit_chunks_and_publish_once(
        self,
        *,
        job: ClaimedJob,
        chunks: list[ChunkCandidate],
        vectors: Sequence[Sequence[float]],
        scan_status: str,
    ) -> None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=job.tenant_id,
            project_id=job.project_id,
        ) as uow:
            # Global lock order: documents -> document_versions -> document_builds -> jobs
            doc_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, status, published_version_id
                        FROM public.documents
                        WHERE id = :doc_id
                        FOR UPDATE
                        """
                    ),
                    {"doc_id": job.document_id},
                )
            ).mappings().first()
            ver_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, version_no, status
                        FROM public.document_versions
                        WHERE id = :ver_id
                        FOR UPDATE
                        """
                    ),
                    {"ver_id": job.version_id},
                )
            ).mappings().first()
            await uow.session.execute(
                text("SELECT id FROM public.document_builds WHERE id = :build_id FOR UPDATE"),
                {"build_id": job.build_id},
            )
            job_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id
                        FROM public.document_processing_jobs
                        WHERE id = :job_id
                          AND status = 'running'
                          AND lease_epoch = :lease_epoch
                          AND lease_until > now()
                        FOR UPDATE
                        """
                    ),
                    {"job_id": job.job_id, "lease_epoch": job.lease_epoch},
                )
            ).mappings().first()

            if job_row is None:
                raise _LeaseFenceLostError()
            if doc_row is None or ver_row is None or str(doc_row["status"]) != "active":
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_builds
                        SET status = 'cancelled', finished_at = now()
                        WHERE id = :build_id
                        """
                    ),
                    {"build_id": job.build_id},
                )
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_processing_jobs
                        SET status = 'cancelled', finished_at = now(), updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job.job_id},
                )
                return

            this_version_no = int(ver_row["version_no"])
            pub_ver_id = (
                UUID(str(doc_row["published_version_id"]))
                if doc_row["published_version_id"] is not None
                else None
            )
            pub_ver_row: Any = None
            if pub_ver_id is not None and pub_ver_id != job.version_id:
                pub_ver_row = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, version_no
                            FROM public.document_versions
                            WHERE id = :pub_ver_id
                            FOR UPDATE
                            """
                        ),
                        {"pub_ver_id": pub_ver_id},
                    )
                ).mappings().first()

            if pub_ver_row is not None and int(pub_ver_row["version_no"]) > this_version_no:
                # Out-of-order guard: never regress published_version_id to an older version
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_versions
                        SET status = 'superseded',
                            scan_status = :scan_status,
                            superseded_at = now(),
                            history_expires_at = now() + interval '30 days'
                        WHERE id = :ver_id
                        """
                    ),
                    {"scan_status": scan_status, "ver_id": job.version_id},
                )
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_builds
                        SET status = 'cancelled',
                            finished_at = now(),
                            error_code = 'SUPERSEDED_BEFORE_PUBLISH',
                            error_message = 'Newer document version is already published'
                        WHERE id = :build_id
                        """
                    ),
                    {"build_id": job.build_id},
                )
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_processing_jobs
                        SET status = 'cancelled',
                            finished_at = now(),
                            updated_at = now(),
                            error_code = 'SUPERSEDED_BEFORE_PUBLISH',
                            error_message = 'Newer document version is already published'
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job.job_id},
                )
                return

            # Resolve embedding_space_id for target generation
            gen_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT embedding_space_id
                        FROM public.index_generations
                        WHERE id = :gen_id
                        """
                    ),
                    {"gen_id": job.generation_id},
                )
            ).mappings().one()
            embedding_space_id = UUID(str(gen_row["embedding_space_id"]))

            # Clear partial build chunks if any, then insert all new chunks
            await uow.session.execute(
                text("DELETE FROM public.document_chunks WHERE build_id = :build_id"),
                {"build_id": job.build_id},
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
                        "tenant_id": job.tenant_id,
                        "project_id": job.project_id,
                        "kb_id": job.kb_id,
                        "document_id": job.document_id,
                        "version_id": job.version_id,
                        "generation_id": job.generation_id,
                        "build_id": job.build_id,
                        "chunk_index": chunk.chunk_index,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "section_path": chunk.section_path,
                        "content": chunk.content,
                        "token_count": chunk.token_count,
                        "search_doc": search_doc,
                        "embedding": _vector_literal(vec),
                        "embedding_space_id": embedding_space_id,
                        "embedding_dimension": job.dimension,
                    },
                )

            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_builds
                    SET is_selected = false
                    WHERE tenant_id = :tenant_id
                      AND project_id = :project_id
                      AND version_id = :ver_id
                      AND generation_id = :gen_id
                      AND is_selected = true
                      AND id <> :build_id
                    """
                ),
                {
                    "tenant_id": job.tenant_id,
                    "project_id": job.project_id,
                    "ver_id": job.version_id,
                    "gen_id": job.generation_id,
                    "build_id": job.build_id,
                },
            )

            if pub_ver_row is not None:
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_versions
                        SET status = 'superseded',
                            superseded_at = now(),
                            history_expires_at = now() + interval '30 days'
                        WHERE id = :pub_ver_id AND status = 'published'
                        """
                    ),
                    {"pub_ver_id": pub_ver_id},
                )

            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_versions
                    SET status = 'published',
                        scan_status = :scan_status,
                        published_at = now()
                    WHERE id = :ver_id
                    """
                ),
                {"scan_status": scan_status, "ver_id": job.version_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.documents
                    SET published_version_id = :ver_id,
                        revision = revision + 1,
                        updated_at = now()
                    WHERE id = :doc_id
                    """
                ),
                {"ver_id": job.version_id, "doc_id": job.document_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_builds
                    SET status = 'published',
                        is_selected = true,
                        chunk_count = :chunk_count,
                        error_code = NULL,
                        error_message = NULL,
                        finished_at = now()
                    WHERE id = :build_id
                    """
                ),
                {"chunk_count": len(chunks), "build_id": job.build_id},
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_processing_jobs
                    SET status = 'succeeded',
                        error_code = NULL,
                        error_message = NULL,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {"job_id": job.job_id},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tenant_id, :project_id, NULL, 'document_version.published',
                        'document_version', :ver_id, 'succeeded', :request_id,
                        CAST(:metadata_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": job.tenant_id,
                    "project_id": job.project_id,
                    "ver_id": job.version_id,
                    "request_id": f"job-{job.job_id}",
                    "metadata_json": json.dumps(
                        {
                            "document_id": str(job.document_id),
                            "build_id": str(job.build_id),
                            "chunk_count": len(chunks),
                        }
                    ),
                },
            )

    async def _record_job_failure(
        self,
        *,
        job: ClaimedJob,
        error_code: str,
        error_message: str,
        retryable: bool,
        scan_status: str,
    ) -> None:
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=job.tenant_id,
            project_id=job.project_id,
        ) as uow:
            await uow.session.execute(
                text("SELECT id FROM public.documents WHERE id = :doc_id FOR UPDATE"),
                {"doc_id": job.document_id},
            )
            await uow.session.execute(
                text("SELECT id FROM public.document_versions WHERE id = :ver_id FOR UPDATE"),
                {"ver_id": job.version_id},
            )
            await uow.session.execute(
                text("SELECT id FROM public.document_builds WHERE id = :build_id FOR UPDATE"),
                {"build_id": job.build_id},
            )
            job_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id
                        FROM public.document_processing_jobs
                        WHERE id = :job_id
                          AND status = 'running'
                          AND lease_epoch = :lease_epoch
                        FOR UPDATE
                        """
                    ),
                    {"job_id": job.job_id, "lease_epoch": job.lease_epoch},
                )
            ).mappings().first()
            if job_row is None:
                return

            should_requeue = retryable and job.attempt < job.max_attempts
            if should_requeue:
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.document_processing_jobs
                        SET status = 'queued',
                            lease_owner = NULL,
                            lease_until = NULL,
                            error_code = :error_code,
                            error_message = :error_message,
                            updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {
                        "job_id": job.job_id,
                        "error_code": error_code,
                        "error_message": error_message,
                    },
                )
                return

            final_job_status = "dead_letter" if retryable else "failed"
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_processing_jobs
                    SET status = :final_status,
                        error_code = :error_code,
                        error_message = :error_message,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {
                    "final_status": final_job_status,
                    "error_code": error_code,
                    "error_message": error_message,
                    "job_id": job.job_id,
                },
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_builds
                    SET status = 'failed',
                        error_code = :error_code,
                        error_message = :error_message,
                        finished_at = now()
                    WHERE id = :build_id
                    """
                ),
                {
                    "build_id": job.build_id,
                    "error_code": error_code,
                    "error_message": error_message,
                },
            )
            await uow.session.execute(
                text(
                    """
                    UPDATE public.document_versions
                    SET status = CASE
                            WHEN status IN ('uploaded', 'processing') THEN 'failed'
                            ELSE status
                        END,
                        scan_status = :scan_status
                    WHERE id = :ver_id
                    """
                ),
                {"scan_status": scan_status, "ver_id": job.version_id},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tenant_id, :project_id, NULL, 'document_job.failed',
                        'document_processing_job', :job_id, 'failed', :request_id,
                        CAST(:metadata_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": job.tenant_id,
                    "project_id": job.project_id,
                    "job_id": job.job_id,
                    "request_id": f"job-{job.job_id}",
                    "metadata_json": json.dumps(
                        {
                            "document_id": str(job.document_id),
                            "version_id": str(job.version_id),
                            "error_code": error_code,
                        }
                    ),
                },
            )
