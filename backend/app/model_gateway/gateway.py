"""Unified ModelGateway enforcing outbound policies, hard budgets, and concurrency slots."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.scope import ProjectScope
from app.access.service import VerifiedContext, parse_if_match_revision
from app.core.config import Settings, get_settings
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.logging import get_logger
from app.model_gateway.budget import (
    ConcurrencySlotManager,
    HardBudgetManager,
    compute_actual_cost_micro,
    estimate_call_upper_bound,
)
from app.model_gateway.endpoint_policy import validate_endpoint_url
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.protocols import (
    ChatMessage,
    GatewayError,
    GatewayRateLimitError,
    GatewayTimeoutError,
    Generation,
    ModelCall,
)
from app.model_gateway.schemas import (
    ModelProbeResult,
    ModelProfileSummary,
    ProjectAiSettingsDetail,
    TenantUsageSummary,
    UpdateProjectAiSettingsRequest,
)

logger = get_logger(__name__)

DEFAULT_CHAT_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000801")
DEFAULT_EMBED_1024_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000802")
DEFAULT_RERANK_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000803")
DEFAULT_EMBED_1536_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000804")
DEFAULT_EMBED_3072_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000805")
DEFAULT_VISION_OCR_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000806")
DEEPSEEK_CHAT_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000811")
QWEN_EMBED_V3_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000812")
QWEN_EMBED_V3_SPACE_ID = UUID("01930000-0000-7000-8000-000000000911")
QWEN_VL_OCR_PROFILE_ID = UUID("01930000-0000-7000-8000-000000000813")

_DATA_CLASS_RANK: dict[str, int] = {"public": 1, "internal": 2, "confidential": 3}

_HTTP_ADAPTER_BUILDER: Callable[..., Any] | None = None


def register_http_adapter_builder(builder: Callable[..., Any]) -> None:
    """Register runtime HTTP adapter factory from app.model_gateway.adapters."""
    global _HTTP_ADAPTER_BUILDER
    _HTTP_ADAPTER_BUILDER = builder


@dataclass(frozen=True)
class ResolvedProfile:
    """Resolved model profile with pricing and outbound policy parameters."""

    id: UUID
    name: str
    provider: str
    model_revision: str
    model_type: str
    endpoint_class: str
    base_url: str
    credential_ref: str
    embedding_dimension: int | None
    embedding_space_id: UUID | None
    supports_hard_budget: bool
    max_input_tokens: int
    max_output_tokens: int
    input_cost_per_1k_micro: int
    output_cost_per_1k_micro: int
    data_region: str
    max_allowed_data_class: str
    hard_budget_enabled: bool


class ModelGatewayService:
    """Centralized gateway for doc_embed, query_embed, rerank, rewrite, and chat calls."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Settings | None = None,
        fake_overrides: dict[str, FakeProvider] | None = None,
        max_qa_slots: int = 8,
        max_ingestion_slots: int = 4,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings or get_settings()
        self._budget = HardBudgetManager(session_factory)
        self._slots = ConcurrencySlotManager(session_factory)
        self._fake_overrides = dict(fake_overrides or {})
        self._max_qa_slots = max_qa_slots
        self._max_ingestion_slots = max_ingestion_slots

    def _resolve_credential(self, credential_ref: str) -> str:
        env_val = os.environ.get(credential_ref, "").strip()
        if env_val:
            return env_val
        attr_val = getattr(self._settings, credential_ref.lower(), "")
        return str(attr_val).strip()

    def _build_adapter(self, profile: ResolvedProfile) -> Any:
        if profile.provider == "fake":
            override = self._fake_overrides.get(profile.model_type)
            if override is not None:
                return override
            dim = profile.embedding_dimension or 1024
            return FakeProvider(
                dimension=dim,
                mode="normal",
                model_revision=profile.model_revision,
            )

        validate_endpoint_url(
            profile.base_url,
            endpoint_class=profile.endpoint_class,
            allowed_intranet_hosts=self._settings.allowed_intranet_model_hosts,
            allowed_public_domains=self._settings.allowed_public_model_domains,
            allow_proxy_fake_ip=self._settings.allow_proxy_fake_ip_dns,
        )
        if _HTTP_ADAPTER_BUILDER is None:
            raise AppError(
                status_code=503,
                code="DEPENDENCY_UNAVAILABLE",
                message="HTTP model adapters are not initialized",
            )
        api_key = self._resolve_credential(profile.credential_ref) if profile.credential_ref else ""
        if profile.credential_ref and not api_key:
            raise GatewayError(
                "MISSING_CREDENTIAL",
                f"API key env '{profile.credential_ref}' is not set",
            )
        return _HTTP_ADAPTER_BUILDER(
            provider=profile.provider,
            base_url=profile.base_url,
            api_key=api_key,
            model_name=profile.model_revision,
            endpoint_class=profile.endpoint_class,
            allowed_intranet_hosts=self._settings.allowed_intranet_model_hosts,
            allowed_public_domains=self._settings.allowed_public_model_domains,
            allow_proxy_fake_ip=self._settings.allow_proxy_fake_ip_dns,
            embedding_dimension=profile.embedding_dimension,
        )

    async def authorize_and_resolve_profile(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        profile_id: UUID,
        expected_type: str,
        data_class: str,
    ) -> ResolvedProfile:
        """Enforce tenant grants, endpoint allowlist, data class, and project bounds."""
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT mp.id, mp.name, mp.provider, mp.model_revision, mp.model_type,
                               mp.endpoint_class, mp.base_url, mp.credential_ref,
                               mp.embedding_dimension, mp.embedding_space_id,
                               mp.supports_hard_budget, mp.max_input_tokens, mp.max_output_tokens,
                               mp.input_cost_per_1k_micro, mp.output_cost_per_1k_micro,
                               mp.data_region, mp.max_allowed_data_class,
                               mp.enabled AS profile_enabled,
                               tmg.allowed_data_class AS tenant_allowed_data_class,
                               tmg.allowed_regions AS tenant_allowed_regions,
                               tmg.enabled AS grant_enabled,
                               pai.max_data_class AS project_max_data_class,
                               pai.hard_budget_enabled AS project_hard_budget_enabled
                        FROM public.model_profiles AS mp
                        LEFT JOIN public.tenant_model_grants AS tmg
                          ON tmg.profile_id = mp.id AND tmg.tenant_id = :tenant_id
                        LEFT JOIN public.project_ai_settings AS pai
                          ON pai.tenant_id = :tenant_id AND pai.project_id = :project_id
                        WHERE mp.id = :profile_id
                        """
                    ),
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "profile_id": profile_id,
                    },
                )
            ).mappings().first()

        if row is None:
            raise AppError(
                status_code=404,
                code="MODEL_PROFILE_NOT_FOUND",
                message="Model profile not found",
            )
        if str(row["model_type"]) != expected_type:
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message=f"Expected model_type '{expected_type}', got '{row['model_type']}'",
            )
        if not bool(row["profile_enabled"]) or not bool(row["grant_enabled"]):
            raise AppError(
                status_code=403,
                code="OUTBOUND_POLICY_DENIED",
                message="Model profile is disabled or not granted to this tenant",
            )

        req_rank = _DATA_CLASS_RANK[data_class]
        if _DATA_CLASS_RANK[str(row["max_allowed_data_class"])] < req_rank:
            raise AppError(
                status_code=403,
                code="OUTBOUND_POLICY_DENIED",
                message="Model profile data classification ceiling blocks outbound payload",
            )
        if _DATA_CLASS_RANK[str(row["tenant_allowed_data_class"])] < req_rank:
            raise AppError(
                status_code=403,
                code="OUTBOUND_POLICY_DENIED",
                message="Tenant outbound data classification policy blocks this model",
            )
        if (
            row["project_max_data_class"] is not None
            and _DATA_CLASS_RANK[str(row["project_max_data_class"])] < req_rank
        ):
            raise AppError(
                status_code=403,
                code="OUTBOUND_POLICY_DENIED",
                message="Project outbound data classification policy blocks this model",
            )
        allowed_regions = list(row["tenant_allowed_regions"] or [])
        if str(row["data_region"]) not in allowed_regions:
            raise AppError(
                status_code=403,
                code="OUTBOUND_POLICY_DENIED",
                message=f"Model data region '{row['data_region']}' not permitted by tenant grant",
            )

        try:
            validate_endpoint_url(
                str(row["base_url"]),
                endpoint_class=str(row["endpoint_class"]),
                allowed_intranet_hosts=self._settings.allowed_intranet_model_hosts,
                allowed_public_domains=self._settings.allowed_public_model_domains,
                allow_proxy_fake_ip=self._settings.allow_proxy_fake_ip_dns,
            )
        except GatewayError as exc:
            raise AppError(status_code=403, code=exc.code, message=exc.message) from exc

        hard_budget = (
            bool(row["project_hard_budget_enabled"])
            if row["project_hard_budget_enabled"] is not None
            else True
        )
        if hard_budget and not bool(row["supports_hard_budget"]):
            raise AppError(
                status_code=409,
                code="CONFLICT",
                message="Hard budget mode requires a profile supporting upper-bound pricing",
            )

        return ResolvedProfile(
            id=UUID(str(row["id"])),
            name=str(row["name"]),
            provider=str(row["provider"]),
            model_revision=str(row["model_revision"]),
            model_type=str(row["model_type"]),
            endpoint_class=str(row["endpoint_class"]),
            base_url=str(row["base_url"]),
            credential_ref=str(row["credential_ref"]),
            embedding_dimension=(
                int(row["embedding_dimension"]) if row["embedding_dimension"] is not None else None
            ),
            embedding_space_id=(
                UUID(str(row["embedding_space_id"])) if row["embedding_space_id"] else None
            ),
            supports_hard_budget=bool(row["supports_hard_budget"]),
            max_input_tokens=int(row["max_input_tokens"]),
            max_output_tokens=int(row["max_output_tokens"]),
            input_cost_per_1k_micro=int(row["input_cost_per_1k_micro"]),
            output_cost_per_1k_micro=int(row["output_cost_per_1k_micro"]),
            data_region=str(row["data_region"]),
            max_allowed_data_class=str(row["max_allowed_data_class"]),
            hard_budget_enabled=hard_budget,
        )

    async def embed_texts(
        self,
        *,
        scope: ProjectScope,
        profile_id: UUID,
        request_id: str,
        call_seq: int,
        texts: Sequence[str],
        purpose: Literal["document", "query"],
        data_class: str = "confidential",
        timeout_seconds: float = 15.0,
    ) -> tuple[Sequence[Sequence[float]], str]:
        """Run outbound-checked, budget-reserved, slot-limited embedding generation."""
        profile = await self.authorize_and_resolve_profile(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            profile_id=profile_id,
            expected_type="embedding",
            data_class=data_class,
        )
        pool_type = "ingestion_worker" if purpose == "document" else "qa_online"
        max_slots = self._max_ingestion_slots if purpose == "document" else self._max_qa_slots
        holder = f"{request_id}:{call_seq}"
        call_kind = "doc_embed" if purpose == "document" else "query_embed"
        est_tokens, est_cost = estimate_call_upper_bound(
            input_texts=texts,
            max_output_tokens=0,
            input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
            output_cost_per_1k_micro=0,
        )

        slot_no = await self._slots.acquire(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            pool_type=pool_type,
            max_slots=max_slots,
            holder_id=holder,
        )
        try:
            reservation = await self._budget.reserve(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                call_kind=call_kind,
                reserve_tokens=est_tokens,
                reserve_cost_micro=est_cost,
                hard_budget=profile.hard_budget_enabled,
            )
            call = ModelCall(
                scope=scope,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                timeout_seconds=timeout_seconds,
            )
            t0 = time.monotonic()
            try:
                adapter = self._build_adapter(profile)
                vectors = await adapter.embed(call, texts, purpose=purpose)
            except GatewayTimeoutError as exc:
                await self._budget.mark_unknown(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=504, code=exc.code, message=exc.message) from exc
            except GatewayRateLimitError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(
                    status_code=429,
                    code=exc.code,
                    message=exc.message,
                    headers={"Retry-After": "1"},
                ) from exc
            except GatewayError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=503, code=exc.code, message=exc.message) from exc

            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            actual_tokens = max(1, sum(len(t) for t in texts) // 2)
            actual_cost = compute_actual_cost_micro(
                input_tokens=actual_tokens,
                output_tokens=0,
                input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
                output_cost_per_1k_micro=0,
            )
            await self._budget.settle(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                call_record_id=reservation.call_record_id,
                actual_tokens=actual_tokens,
                actual_cost_micro=actual_cost,
                model_revision=profile.model_revision,
                latency_ms=latency_ms,
            )
            return vectors, profile.model_revision
        finally:
            await self._slots.release(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                pool_type=pool_type,
                slot_no=slot_no,
                holder_id=holder,
            )

    async def rank_passages(
        self,
        *,
        scope: ProjectScope,
        profile_id: UUID,
        request_id: str,
        call_seq: int,
        query: str,
        passages: Sequence[str],
        data_class: str = "confidential",
        timeout_seconds: float = 8.0,
    ) -> tuple[Sequence[int], str]:
        """Run outbound-checked, budget-reserved passage reranking."""
        profile = await self.authorize_and_resolve_profile(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            profile_id=profile_id,
            expected_type="reranker",
            data_class=data_class,
        )
        holder = f"{request_id}:{call_seq}"
        est_tokens, est_cost = estimate_call_upper_bound(
            input_texts=[query, *passages],
            max_output_tokens=0,
            input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
            output_cost_per_1k_micro=0,
        )
        slot_no = await self._slots.acquire(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            pool_type="qa_online",
            max_slots=self._max_qa_slots,
            holder_id=holder,
        )
        try:
            reservation = await self._budget.reserve(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                call_kind="rerank",
                reserve_tokens=est_tokens,
                reserve_cost_micro=est_cost,
                hard_budget=profile.hard_budget_enabled,
            )
            call = ModelCall(
                scope=scope,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                timeout_seconds=timeout_seconds,
            )
            t0 = time.monotonic()
            try:
                adapter = self._build_adapter(profile)
                order = await adapter.rank(call, query, passages)
            except GatewayTimeoutError as exc:
                await self._budget.mark_unknown(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=504, code=exc.code, message=exc.message) from exc
            except GatewayError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=503, code=exc.code, message=exc.message) from exc

            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            actual_tokens = max(1, (len(query) + sum(len(p) for p in passages)) // 2)
            actual_cost = compute_actual_cost_micro(
                input_tokens=actual_tokens,
                output_tokens=0,
                input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
                output_cost_per_1k_micro=0,
            )
            await self._budget.settle(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                call_record_id=reservation.call_record_id,
                actual_tokens=actual_tokens,
                actual_cost_micro=actual_cost,
                model_revision=profile.model_revision,
                latency_ms=latency_ms,
            )
            return order, profile.model_revision
        finally:
            await self._slots.release(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                pool_type="qa_online",
                slot_no=slot_no,
                holder_id=holder,
            )

    async def generate_chat(
        self,
        *,
        scope: ProjectScope,
        profile_id: UUID,
        request_id: str,
        call_seq: int,
        messages: Sequence[ChatMessage],
        max_output_tokens: int,
        call_kind: Literal["chat", "rewrite"] = "chat",
        data_class: str = "confidential",
        timeout_seconds: float = 15.0,
    ) -> Generation:
        """Run outbound-checked, budget-reserved, slot-limited chat/rewrite generation."""
        profile = await self.authorize_and_resolve_profile(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            profile_id=profile_id,
            expected_type="chat",
            data_class=data_class,
        )
        bounded_output = min(max_output_tokens, max(1, profile.max_output_tokens))
        holder = f"{request_id}:{call_seq}"
        est_tokens, est_cost = estimate_call_upper_bound(
            input_texts=[m.content for m in messages],
            max_output_tokens=bounded_output,
            input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
            output_cost_per_1k_micro=profile.output_cost_per_1k_micro,
        )

        slot_no = await self._slots.acquire(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            pool_type="qa_online",
            max_slots=self._max_qa_slots,
            holder_id=holder,
        )
        try:
            reservation = await self._budget.reserve(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                call_kind=call_kind,
                reserve_tokens=est_tokens,
                reserve_cost_micro=est_cost,
                hard_budget=profile.hard_budget_enabled,
            )
            call = ModelCall(
                scope=scope,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                timeout_seconds=timeout_seconds,
            )
            t0 = time.monotonic()
            try:
                adapter = self._build_adapter(profile)
                gen: Generation = await adapter.generate(call, messages, bounded_output)
            except GatewayTimeoutError as exc:
                await self._budget.mark_unknown(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=504, code=exc.code, message=exc.message) from exc
            except GatewayRateLimitError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(
                    status_code=429,
                    code=exc.code,
                    message=exc.message,
                    headers={"Retry-After": "1"},
                ) from exc
            except GatewayError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=503, code=exc.code, message=exc.message) from exc

            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            in_tok = gen.input_tokens if gen.input_tokens is not None else max(
                1, sum(len(m.content) for m in messages) // 4
            )
            out_tok = gen.output_tokens if gen.output_tokens is not None else max(
                1, len(gen.text) // 4
            )
            actual_cost = compute_actual_cost_micro(
                input_tokens=in_tok,
                output_tokens=out_tok,
                input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
                output_cost_per_1k_micro=profile.output_cost_per_1k_micro,
            )
            await self._budget.settle(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                call_record_id=reservation.call_record_id,
                actual_tokens=in_tok + out_tok,
                actual_cost_micro=actual_cost,
                model_revision=gen.model_revision,
                latency_ms=latency_ms,
            )
            return gen
        finally:
            await self._slots.release(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                pool_type="qa_online",
                slot_no=slot_no,
                holder_id=holder,
            )

    async def ocr_image(
        self,
        *,
        scope: ProjectScope,
        profile_id: UUID,
        request_id: str,
        call_seq: int,
        image_png_bytes: bytes,
        prompt: str,
        data_class: str = "confidential",
        max_output_tokens: int = 4096,
        timeout_seconds: float = 45.0,
    ) -> Generation:
        """Run outbound-checked, budget-reserved, audited Vision OCR generation."""
        profile = await self.authorize_and_resolve_profile(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            profile_id=profile_id,
            expected_type="vision_ocr",
            data_class=data_class,
        )
        bounded_output = min(max_output_tokens, max(1, profile.max_output_tokens))
        holder = f"{request_id}:{call_seq}"
        est_in_tokens = max(1500, len(prompt) + 1200)
        est_tokens = est_in_tokens + bounded_output
        est_cost = compute_actual_cost_micro(
            input_tokens=est_in_tokens,
            output_tokens=bounded_output,
            input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
            output_cost_per_1k_micro=profile.output_cost_per_1k_micro,
        )

        slot_no = await self._slots.acquire(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            pool_type="ingestion_worker",
            max_slots=self._max_ingestion_slots,
            holder_id=holder,
        )
        try:
            reservation = await self._budget.reserve(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                call_kind="vision_ocr",
                reserve_tokens=est_tokens,
                reserve_cost_micro=est_cost,
                hard_budget=profile.hard_budget_enabled,
            )
            call = ModelCall(
                scope=scope,
                request_id=request_id,
                call_seq=call_seq,
                profile_id=profile.id,
                timeout_seconds=timeout_seconds,
            )
            t0 = time.monotonic()
            try:
                adapter = self._build_adapter(profile)
                gen: Generation = await adapter.ocr_image(
                    call,
                    image_png_bytes,
                    prompt,
                    max_output_tokens=bounded_output,
                )
            except GatewayTimeoutError as exc:
                await self._budget.mark_unknown(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=504, code=exc.code, message=exc.message) from exc
            except GatewayRateLimitError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(
                    status_code=429,
                    code=exc.code,
                    message=exc.message,
                    headers={"Retry-After": "1"},
                ) from exc
            except GatewayError as exc:
                await self._budget.release(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    call_record_id=reservation.call_record_id,
                    error_code=exc.code,
                )
                raise AppError(status_code=503, code=exc.code, message=exc.message) from exc

            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            in_tok = (
                gen.input_tokens
                if gen.input_tokens is not None
                else max(256, len(prompt) // 2 + len(image_png_bytes) // 512)
            )
            out_tok = (
                gen.output_tokens if gen.output_tokens is not None else max(1, len(gen.text) // 4)
            )
            actual_cost = compute_actual_cost_micro(
                input_tokens=in_tok,
                output_tokens=out_tok,
                input_cost_per_1k_micro=profile.input_cost_per_1k_micro,
                output_cost_per_1k_micro=profile.output_cost_per_1k_micro,
            )
            await self._budget.settle(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                call_record_id=reservation.call_record_id,
                actual_tokens=in_tok + out_tok,
                actual_cost_micro=actual_cost,
                model_revision=gen.model_revision,
                latency_ms=latency_ms,
            )
            async with ScopedUnitOfWork(
                self._session_factory,
                user_id=scope.user_id,
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
            ) as uow:
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.audit_events (
                            tenant_id, project_id, actor_id, action,
                            resource_type, resource_id, result, request_id, metadata_json
                        ) VALUES (
                            :tenant_id, :project_id, NULL, 'model_gateway.vision_ocr_called',
                            'model_profile', :profile_id, 'succeeded', :request_id,
                            CAST(:metadata_json AS jsonb)
                        )
                        """
                    ),
                    {
                        "tenant_id": scope.tenant_id,
                        "project_id": scope.project_id,
                        "profile_id": profile.id,
                        "request_id": request_id,
                        "metadata_json": json.dumps(
                            {
                                "provider": profile.provider,
                                "model_revision": gen.model_revision,
                                "data_class": data_class,
                                "latency_ms": latency_ms,
                            }
                        ),
                    },
                )
            return gen
        finally:
            await self._slots.release(
                tenant_id=scope.tenant_id,
                project_id=scope.project_id,
                pool_type="ingestion_worker",
                slot_no=slot_no,
                holder_id=holder,
            )

    async def list_project_model_profiles(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
    ) -> list[ModelProfileSummary]:
        """List model profiles granted to this tenant for project selection."""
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
                        SELECT mp.id, mp.name, mp.provider, mp.model_revision, mp.model_type,
                               mp.endpoint_class, mp.embedding_dimension, mp.embedding_space_id,
                               mp.supports_hard_budget, mp.data_region,
                               mp.max_allowed_data_class,
                               tmg.allowed_data_class AS tenant_allowed_data_class,
                               (mp.enabled AND tmg.enabled) AS effective_enabled
                        FROM public.tenant_model_grants AS tmg
                        JOIN public.model_profiles AS mp ON mp.id = tmg.profile_id
                        WHERE tmg.tenant_id = :tenant_id
                        ORDER BY mp.model_type ASC, mp.name ASC
                        """
                    ),
                    {"tenant_id": tenant_id},
                )
            ).mappings().all()

        return [
            ModelProfileSummary(
                id=UUID(str(r["id"])),
                name=str(r["name"]),
                provider=str(r["provider"]),
                model_revision=str(r["model_revision"]),
                model_type=str(r["model_type"]),
                endpoint_class=str(r["endpoint_class"]),
                embedding_dimension=(
                    int(r["embedding_dimension"])
                    if r["embedding_dimension"] is not None
                    else None
                ),
                embedding_space_id=(
                    UUID(str(r["embedding_space_id"])) if r["embedding_space_id"] else None
                ),
                supports_hard_budget=bool(r["supports_hard_budget"]),
                data_region=str(r["data_region"]),
                max_allowed_data_class=r["max_allowed_data_class"],
                tenant_allowed_data_class=r["tenant_allowed_data_class"],
                enabled=bool(r["effective_enabled"]),
            )
            for r in rows
        ]

    async def get_project_ai_settings(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
    ) -> ProjectAiSettingsDetail:
        """Fetch current project AI settings (or defaults if not yet customized)."""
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
                        SELECT tenant_id, project_id, chat_profile_id, embedding_profile_id,
                               reranker_profile_id, max_data_class, hard_budget_enabled,
                               revision, updated_at
                        FROM public.project_ai_settings
                        WHERE tenant_id = :tenant_id AND project_id = :project_id
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id},
                )
            ).mappings().first()

        if row is None:
            return ProjectAiSettingsDetail(
                tenant_id=tenant_id,
                project_id=project_id,
                chat_profile_id=DEFAULT_CHAT_PROFILE_ID,
                embedding_profile_id=DEFAULT_EMBED_1024_PROFILE_ID,
                reranker_profile_id=DEFAULT_RERANK_PROFILE_ID,
                max_data_class="confidential",
                hard_budget_enabled=True,
                revision=1,
                updated_at=datetime.now(UTC),
            )
        return ProjectAiSettingsDetail(
            tenant_id=UUID(str(row["tenant_id"])),
            project_id=UUID(str(row["project_id"])),
            chat_profile_id=UUID(str(row["chat_profile_id"])),
            embedding_profile_id=UUID(str(row["embedding_profile_id"])),
            reranker_profile_id=(
                UUID(str(row["reranker_profile_id"])) if row["reranker_profile_id"] else None
            ),
            max_data_class=row["max_data_class"],
            hard_budget_enabled=bool(row["hard_budget_enabled"]),
            revision=int(row["revision"]),
            updated_at=row["updated_at"],
        )

    async def update_project_ai_settings(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        if_match: str | None,
        body: UpdateProjectAiSettingsRequest,
        request_id: str,
    ) -> ProjectAiSettingsDetail:
        """Update project AI settings enforcing optimistic locking and tenant grants."""
        expected_revision = parse_if_match_revision(if_match)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            existing = (
                await uow.session.execute(
                    text(
                        """
                        SELECT revision
                        FROM public.project_ai_settings
                        WHERE tenant_id = :tenant_id AND project_id = :project_id
                        FOR UPDATE
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id},
                )
            ).mappings().first()

            if existing is not None and int(existing["revision"]) != expected_revision:
                raise AppError(
                    status_code=409,
                    code="REVISION_CONFLICT",
                    message="Project AI settings modified concurrently; refresh revision",
                )
            if existing is None and expected_revision != 1:
                raise AppError(
                    status_code=409,
                    code="REVISION_CONFLICT",
                    message="Initial project AI settings require If-Match: \"1\"",
                )

            try:
                async with uow.session.begin_nested():
                    await uow.session.execute(
                        text(
                            """
                            INSERT INTO public.project_ai_settings (
                                tenant_id, project_id, chat_profile_id, embedding_profile_id,
                                reranker_profile_id, max_data_class, hard_budget_enabled,
                                revision, updated_by, updated_at
                            ) VALUES (
                                :tenant_id, :project_id, :chat_profile_id, :embedding_profile_id,
                                :reranker_profile_id, :max_data_class, :hard_budget_enabled,
                                2, :updated_by, now()
                            )
                            ON CONFLICT (tenant_id, project_id) DO UPDATE
                            SET chat_profile_id = EXCLUDED.chat_profile_id,
                                embedding_profile_id = EXCLUDED.embedding_profile_id,
                                reranker_profile_id = EXCLUDED.reranker_profile_id,
                                max_data_class = EXCLUDED.max_data_class,
                                hard_budget_enabled = EXCLUDED.hard_budget_enabled,
                                revision = public.project_ai_settings.revision + 1,
                                updated_by = EXCLUDED.updated_by,
                                updated_at = now()
                            """
                        ),
                        {
                            "tenant_id": tenant_id,
                            "project_id": project_id,
                            "chat_profile_id": body.chat_profile_id,
                            "embedding_profile_id": body.embedding_profile_id,
                            "reranker_profile_id": body.reranker_profile_id,
                            "max_data_class": body.max_data_class,
                            "hard_budget_enabled": body.hard_budget_enabled,
                            "updated_by": ctx.user_id,
                        },
                    )
            except IntegrityError as exc:
                raise AppError(
                    status_code=403,
                    code="OUTBOUND_POLICY_DENIED",
                    message="Selected model profile is not granted to this tenant",
                ) from exc

            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tenant_id, :project_id, :actor_id, 'project_ai_settings.updated',
                        'project', :project_id, 'succeeded', :request_id,
                        CAST(:metadata_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor_id": ctx.user_id,
                    "request_id": request_id,
                    "metadata_json": json.dumps(
                        {
                            "chat_profile_id": str(body.chat_profile_id),
                            "embedding_profile_id": str(body.embedding_profile_id),
                            "reranker_profile_id": (
                                str(body.reranker_profile_id)
                                if body.reranker_profile_id
                                else None
                            ),
                            "hard_budget_enabled": body.hard_budget_enabled,
                        }
                    ),
                },
            )

        return await self.get_project_ai_settings(
            ctx=ctx, tenant_id=tenant_id, project_id=project_id
        )

    async def test_model_profile(
        self,
        *,
        ctx: VerifiedContext,
        profile_id: UUID,
    ) -> ModelProbeResult:
        """Platform-admin synthetic probe validating connectivity without tenant payload."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            is_platform_admin=True,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, name, provider, model_revision, model_type,
                               endpoint_class, base_url, credential_ref,
                               embedding_dimension, embedding_space_id,
                               supports_hard_budget, max_input_tokens, max_output_tokens,
                               input_cost_per_1k_micro, output_cost_per_1k_micro,
                               data_region, max_allowed_data_class
                        FROM public.model_profiles
                        WHERE id = :profile_id
                        """
                    ),
                    {"profile_id": profile_id},
                )
            ).mappings().first()

        if row is None:
            raise AppError(
                status_code=404,
                code="MODEL_PROFILE_NOT_FOUND",
                message="Model profile not found",
            )

        profile = ResolvedProfile(
            id=UUID(str(row["id"])),
            name=str(row["name"]),
            provider=str(row["provider"]),
            model_revision=str(row["model_revision"]),
            model_type=str(row["model_type"]),
            endpoint_class=str(row["endpoint_class"]),
            base_url=str(row["base_url"]),
            credential_ref=str(row["credential_ref"]),
            embedding_dimension=(
                int(row["embedding_dimension"]) if row["embedding_dimension"] is not None else None
            ),
            embedding_space_id=(
                UUID(str(row["embedding_space_id"])) if row["embedding_space_id"] else None
            ),
            supports_hard_budget=bool(row["supports_hard_budget"]),
            max_input_tokens=int(row["max_input_tokens"]),
            max_output_tokens=int(row["max_output_tokens"]),
            input_cost_per_1k_micro=int(row["input_cost_per_1k_micro"]),
            output_cost_per_1k_micro=int(row["output_cost_per_1k_micro"]),
            data_region=str(row["data_region"]),
            max_allowed_data_class=str(row["max_allowed_data_class"]),
            hard_budget_enabled=True,
        )
        call = ModelCall(
            scope=ProjectScope(
                tenant_id=UUID("00000000-0000-4000-8000-000000000000"),
                project_id=UUID("00000000-0000-4000-8000-000000000000"),
                user_id=ctx.user_id,
                permissions=frozenset({"platform:probe"}),
            ),
            request_id="platform-synthetic-probe",
            call_seq=1,
            profile_id=profile.id,
            timeout_seconds=10.0,
        )
        t0 = time.monotonic()
        try:
            adapter = self._build_adapter(profile)
            if profile.model_type == "chat":
                gen = await adapter.generate(
                    call,
                    [ChatMessage(role="user", content="Automind synthetic health probe")],
                    max_output_tokens=32,
                )
                if not gen.text.strip():
                    raise GatewayError("EMPTY_MODEL_RESPONSE", "Chat probe returned no text")
                detail = f"chat_ok:{gen.model_revision}"
            elif profile.model_type == "embedding":
                vecs = await adapter.embed(
                    call, ["Automind synthetic health probe"], purpose="query"
                )
                detail = f"embed_dim={len(vecs[0])}"
            elif profile.model_type == "vision_ocr":
                import struct
                import zlib

                def _png_chunk(tag: bytes, data: bytes) -> bytes:
                    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
                    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

                width, height = 16, 16
                raw_rows = b"".join(b"\x00" + (b"\xff\xff\xff" * width) for _ in range(height))
                probe_png = (
                    b"\x89PNG\r\n\x1a\n"
                    + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                    + _png_chunk(b"IDAT", zlib.compress(raw_rows))
                    + _png_chunk(b"IEND", b"")
                )
                gen = await adapter.ocr_image(
                    call,
                    probe_png,
                    "Extract visible text or return EMPTY if blank.",
                    max_output_tokens=64,
                )
                detail = f"vision_ocr_ok:{gen.model_revision}"
            else:
                ranks = await adapter.rank(call, "probe", ["probe alpha", "probe beta"])
                detail = f"rerank_top={ranks[0]}"
            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            return ModelProbeResult(
                profile_id=profile.id,
                model_type=profile.model_type,
                provider=profile.provider,
                model_revision=profile.model_revision,
                ok=True,
                latency_ms=latency_ms,
                detail=detail,
            )
        except GatewayError as exc:
            latency_ms = max(1, int((time.monotonic() - t0) * 1000))
            return ModelProbeResult(
                profile_id=profile.id,
                model_type=profile.model_type,
                provider=profile.provider,
                model_revision=profile.model_revision,
                ok=False,
                latency_ms=latency_ms,
                detail=f"{exc.code}:{exc.message}",
            )

    async def get_tenant_usage_summary(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        budget_date: date | None = None,
    ) -> TenantUsageSummary:
        """Return tenant-level aggregated daily budget usage and call ledger counters."""
        target_date = budget_date or datetime.now(UTC).date()
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
        ) as uow:
            b_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT limit_tokens, reserved_tokens, spent_tokens,
                               limit_cost_micro, reserved_cost_micro, spent_cost_micro
                        FROM public.tenant_daily_budgets
                        WHERE tenant_id = :tenant_id AND budget_date = :budget_date
                        """
                    ),
                    {"tenant_id": tenant_id, "budget_date": target_date},
                )
            ).mappings().first()

            c_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT total_calls, unknown_calls
                        FROM public.app_tenant_model_call_counts(:tenant_id, :budget_date)
                        """
                    ),
                    {"tenant_id": tenant_id, "budget_date": target_date},
                )
            ).mappings().one()

        return TenantUsageSummary(
            tenant_id=tenant_id,
            budget_date=target_date,
            limit_tokens=(
                int(b_row["limit_tokens"])
                if b_row and b_row["limit_tokens"] is not None
                else None
            ),
            reserved_tokens=int(b_row["reserved_tokens"]) if b_row else 0,
            spent_tokens=int(b_row["spent_tokens"]) if b_row else 0,
            limit_cost_micro=(
                int(b_row["limit_cost_micro"])
                if b_row and b_row["limit_cost_micro"] is not None
                else None
            ),
            reserved_cost_micro=int(b_row["reserved_cost_micro"]) if b_row else 0,
            spent_cost_micro=int(b_row["spent_cost_micro"]) if b_row else 0,
            total_calls=int(c_row["total_calls"]),
            unknown_calls=int(c_row["unknown_calls"]),
        )
