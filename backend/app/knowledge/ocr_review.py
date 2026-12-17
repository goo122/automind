"""OCR human review queue service for low-confidence scanned PDFs."""

from __future__ import annotations

import json
import struct
import zlib
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

import pymupdf
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.service import VerifiedContext
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.schemas import Page
from app.knowledge.service import KnowledgeService


class OcrReviewItem(BaseModel):
    """Low-confidence OCR task awaiting or completed by human review."""

    id: UUID
    tenant_id: UUID
    project_id: UUID
    kb_id: UUID
    document_id: UUID
    document_title: str
    version_id: UUID
    job_id: UUID | None = None
    engine: str
    confidence: float
    status: Literal["pending_review", "approved", "rejected", "published"]
    extracted_text: str
    reviewed_text: str | None = None
    page_count: int
    processed_pages: int = 1
    truncated: bool = False
    reviewer_id: UUID | None = None
    review_note: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class SimulateOcrReviewRequest(BaseModel):
    """Optional parameters to enqueue a sample low-confidence scanned OCR review task."""

    document_id: UUID | None = None
    title: str = Field(default="扫描版车况查定评估单（待复核）", min_length=1, max_length=200)
    confidence: float = Field(default=0.68, ge=0.0, le=1.0)
    extracted_text: str | None = Field(default=None, max_length=20000)


class OcrReviewDecisionRequest(BaseModel):
    """Approve corrected OCR text (triggering re-index/publish) or reject task."""

    decision: Literal["approve", "reject"]
    reviewed_text: str | None = Field(default=None, max_length=50000)
    review_note: str | None = Field(default=None, max_length=500)


def _build_minimal_scanned_pdf() -> bytes:
    """Create a minimal single-page raster-only PDF without selectable text."""
    # 16x16 white RGB PNG embedded as image page
    width, height = 16, 16
    raw_scanlines = b"".join(b"\x00" + (b"\xff\xff\xff" * width) for _ in range(height))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_scanlines))
        + _chunk(b"IEND", b"")
    )
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    page.insert_image(pymupdf.Rect(10, 10, 390, 390), stream=png_bytes)
    out = bytes(doc.tobytes())
    doc.close()
    return out


class OcrReviewService:
    """Manages OCR human review queue within tenant/project RLS boundaries."""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_reviews(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
    ) -> Page[OcrReviewItem]:
        """List OCR review tasks in a knowledge base ordered newest first."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT r.id, r.tenant_id, r.project_id, r.kb_id, r.document_id,
                               COALESCE(d.title, '未命名文档') AS document_title,
                               r.version_id, r.job_id, r.engine, r.confidence, r.status,
                               r.extracted_text, r.reviewed_text, r.page_count,
                               r.processed_pages,
                               r.reviewer_id, r.review_note, r.reviewed_at,
                               r.created_at, r.updated_at
                        FROM public.ocr_review_tasks AS r
                        LEFT JOIN public.documents AS d ON d.id = r.document_id
                        WHERE r.kb_id = :kb_id
                        ORDER BY
                            CASE WHEN r.status = 'pending_review' THEN 0 ELSE 1 END ASC,
                            r.created_at DESC
                        LIMIT 50
                        """
                    ),
                    {"kb_id": kb_id},
                )
            ).mappings().all()

        return Page(
            items=[
                OcrReviewItem(
                    id=UUID(str(r["id"])),
                    tenant_id=UUID(str(r["tenant_id"])),
                    project_id=UUID(str(r["project_id"])),
                    kb_id=UUID(str(r["kb_id"])),
                    document_id=UUID(str(r["document_id"])),
                    document_title=str(r["document_title"]),
                    version_id=UUID(str(r["version_id"])),
                    job_id=UUID(str(r["job_id"])) if r["job_id"] else None,
                    engine=str(r["engine"]),
                    confidence=float(r["confidence"]),
                    status=r["status"],
                    extracted_text=str(r["extracted_text"]),
                    reviewed_text=(
                        str(r["reviewed_text"]) if r["reviewed_text"] is not None else None
                    ),
                    page_count=int(r["page_count"]),
                    processed_pages=int(r["processed_pages"]),
                    truncated=int(r["processed_pages"]) < int(r["page_count"]),
                    reviewer_id=UUID(str(r["reviewer_id"])) if r["reviewer_id"] else None,
                    review_note=str(r["review_note"]) if r["review_note"] is not None else None,
                    reviewed_at=r["reviewed_at"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ],
            next_cursor=None,
        )

    async def enqueue_sample_review(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        body: SimulateOcrReviewRequest,
        knowledge_service: KnowledgeService,
        request_id: str,
    ) -> OcrReviewItem:
        """Create a scanned document + low-confidence OCR review task for demonstration."""
        default_ocr_text = (
            f"# {body.title}\n\n"
            "## 扫描件 OCR 识别初稿（置信度偏低，请人工核对关键数字）\n"
            "- 车辆识别代号 VIN：LSVAM2026E9000102\n"
            "- 动力电池 SOH 检测值：76.5%（需按 SOH < 80% 下浮 15%-25% 估值）\n"
            "- 168 项查定结论：漆面左后翼子板补漆（190μm），无重大结构切割焊。\n"
        )
        extracted = (body.extracted_text or "").strip() or default_ocr_text

        if body.document_id is None:
            pdf_bytes = _build_minimal_scanned_pdf()
            upload_res, _ = await knowledge_service.create_document_and_upload(
                ctx=ctx,
                tenant_id=tenant_id,
                project_id=project_id,
                kb_id=kb_id,
                idempotency_key=f"ocr-sim-{uuid4().hex}",
                raw_filename="scan_review_demo.pdf",
                raw_bytes=pdf_bytes,
                title=f"{body.title}_{uuid4().hex[:4]}",
                display_name=body.title,
                category="inspection",
                tags=["ocr", "scan_review"],
                effective_from=None,
                effective_to=None,
                request_id=request_id,
            )
            doc_id = upload_res.document.id
            doc_title = upload_res.document.title
            ver_id = upload_res.version.id
            job_id: UUID | None = upload_res.job.id
        else:
            doc = await knowledge_service.get_document(
                ctx=ctx,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=body.document_id,
            )
            doc_id = doc.id
            doc_title = doc.title
            target_ver = doc.desired_version or doc.published_version
            if target_ver is None:
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="Document has no version to attach OCR review",
                )
            ver_id = target_ver.id
            job_id = doc.latest_job.id if doc.latest_job else None

        review_id = uuid4()
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.ocr_review_tasks (
                        id, tenant_id, project_id, kb_id, document_id, version_id, job_id,
                        engine, confidence, status, extracted_text, page_count, processed_pages
                    ) VALUES (
                        :id, :tid, :pid, :kb_id, :doc_id, :ver_id, :job_id,
                        'mock_paddle_ocr_v1', :confidence, 'pending_review', :extracted, 1, 1
                    )
                    """
                ),
                {
                    "id": review_id,
                    "tid": tenant_id,
                    "pid": project_id,
                    "kb_id": kb_id,
                    "doc_id": doc_id,
                    "ver_id": ver_id,
                    "job_id": job_id,
                    "confidence": round(body.confidence, 4),
                    "extracted": extracted,
                },
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tid, :pid, :actor_id, 'ocr.review_queued',
                        'ocr_review_task', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                    )
                    """
                ),
                {
                    "tid": tenant_id,
                    "pid": project_id,
                    "actor_id": ctx.user_id,
                    "rid": review_id,
                    "req_id": request_id,
                    "meta": json.dumps({"document_id": str(doc_id), "confidence": body.confidence}),
                },
            )

        items = (
            await self.list_reviews(
                ctx=ctx, tenant_id=tenant_id, project_id=project_id, kb_id=kb_id
            )
        ).items
        for item in items:
            if item.id == review_id:
                return item
        return OcrReviewItem(
            id=review_id,
            tenant_id=tenant_id,
            project_id=project_id,
            kb_id=kb_id,
            document_id=doc_id,
            document_title=doc_title,
            version_id=ver_id,
            job_id=job_id,
            engine="mock_paddle_ocr_v1",
            confidence=body.confidence,
            status="pending_review",
            extracted_text=extracted,
            page_count=1,
            processed_pages=1,
            truncated=False,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )

    async def decide_review(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        review_id: UUID,
        body: OcrReviewDecisionRequest,
        knowledge_service: KnowledgeService,
        request_id: str,
    ) -> OcrReviewItem:
        """Approve corrected OCR text (publishing new searchable version) or reject task."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, document_id, kb_id, status, extracted_text
                        FROM public.ocr_review_tasks
                        WHERE id = :rid AND kb_id = :kb_id
                        """
                    ),
                    {"rid": review_id, "kb_id": kb_id},
                )
            ).mappings().first()
            if row is None:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="OCR review task not found",
                )
            if str(row["status"]) != "pending_review":
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="OCR review task has already been decided",
                )
            doc_id = UUID(str(row["document_id"]))
            extracted_text = str(row["extracted_text"])

        if body.decision == "reject":
            async with ScopedUnitOfWork(
                self._session_factory,
                user_id=ctx.user_id,
                tenant_id=tenant_id,
                project_id=project_id,
            ) as uow:
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.ocr_review_tasks
                        SET status = 'rejected',
                            reviewer_id = :reviewer_id,
                            review_note = :note,
                            reviewed_at = now(),
                            updated_at = now()
                        WHERE id = :rid AND status = 'pending_review'
                        """
                    ),
                    {
                        "rid": review_id,
                        "reviewer_id": ctx.user_id,
                        "note": (body.review_note or "").strip() or None,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.audit_events (
                            tenant_id, project_id, actor_id, action,
                            resource_type, resource_id, result, request_id, metadata_json
                        ) VALUES (
                            :tid, :pid, :actor_id, 'ocr.review_rejected',
                            'ocr_review_task', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                        )
                        """
                    ),
                    {
                        "tid": tenant_id,
                        "pid": project_id,
                        "actor_id": ctx.user_id,
                        "rid": review_id,
                        "req_id": request_id,
                        "meta": json.dumps({"document_id": str(doc_id)}),
                    },
                )
        else:
            final_text = (body.reviewed_text or extracted_text).strip()
            if not final_text:
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="Reviewed OCR text cannot be empty",
                )
            live_doc = await knowledge_service.get_document(
                ctx=ctx,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=doc_id,
            )
            base_ver = live_doc.published_version or live_doc.desired_version
            display_name = base_ver.display_name if base_ver else live_doc.title
            category = base_ver.category if base_ver else "inspection"
            tags = list(base_ver.tags) if base_ver else ["ocr", "reviewed"]
            if "ocr_verified" not in tags:
                tags.append("ocr_verified")

            upload_res, _ = await knowledge_service.upload_new_version(
                ctx=ctx,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=doc_id,
                if_match=f'"{live_doc.revision}"',
                idempotency_key=f"ocr-approve-{review_id}",
                raw_filename=f"{live_doc.title}_ocr_reviewed.md",
                raw_bytes=final_text.encode("utf-8"),
                display_name=display_name,
                category=category,
                tags=tags,
                effective_from=base_ver.effective_from if base_ver else None,
                effective_to=base_ver.effective_to if base_ver else None,
                request_id=request_id,
            )

            async with ScopedUnitOfWork(
                self._session_factory,
                user_id=ctx.user_id,
                tenant_id=tenant_id,
                project_id=project_id,
            ) as uow:
                await uow.session.execute(
                    text(
                        """
                        UPDATE public.ocr_review_tasks
                        SET status = 'published',
                            reviewed_text = :reviewed_text,
                            version_id = :ver_id,
                            job_id = :job_id,
                            reviewer_id = :reviewer_id,
                            review_note = :note,
                            reviewed_at = now(),
                            updated_at = now()
                        WHERE id = :rid AND status = 'pending_review'
                        """
                    ),
                    {
                        "rid": review_id,
                        "reviewed_text": final_text,
                        "ver_id": upload_res.version.id,
                        "job_id": upload_res.job.id,
                        "reviewer_id": ctx.user_id,
                        "note": (body.review_note or "").strip() or None,
                    },
                )
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.audit_events (
                            tenant_id, project_id, actor_id, action,
                            resource_type, resource_id, result, request_id, metadata_json
                        ) VALUES (
                            :tid, :pid, :actor_id, 'ocr.review_approved',
                            'ocr_review_task', :rid, 'succeeded', :req_id, CAST(:meta AS jsonb)
                        )
                        """
                    ),
                    {
                        "tid": tenant_id,
                        "pid": project_id,
                        "actor_id": ctx.user_id,
                        "rid": review_id,
                        "req_id": request_id,
                        "meta": json.dumps(
                            {
                                "document_id": str(doc_id),
                                "new_version_id": str(upload_res.version.id),
                            }
                        ),
                    },
                )

        refreshed = (
            await self.list_reviews(
                ctx=ctx, tenant_id=tenant_id, project_id=project_id, kb_id=kb_id
            )
        ).items
        for item in refreshed:
            if item.id == review_id:
                return item
        raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="OCR review not found")
