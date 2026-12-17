"""Grounded QA orchestration with rewrite deps, dual auth check, and zero-body logs."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.scope import ProjectScope
from app.access.service import AccessService, VerifiedContext
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import (
    acquire_idempotency_slot,
    complete_idempotency_slot,
    compute_request_hash,
)
from app.core.logging import get_logger
from app.core.metrics import record_qa_outcome, record_qa_stage
from app.core.schemas import Page
from app.model_gateway.gateway import (
    DEFAULT_CHAT_PROFILE_ID,
    ModelGatewayService,
)
from app.qa.gaps import record_gap
from app.qa.prompt_guard import (
    PROMPT_VERSION,
    PROMPT_VERSION_CATALOG,
    PROMPT_VERSION_GUIDE,
    build_general_automotive_messages,
    build_hybrid_qa_messages,
    build_qa_messages,
    build_rewrite_messages,
    contains_prompt_injection_attack,
    extract_json_object,
    is_greeting_question,
    is_kb_overview_question,
    resolve_answer_source,
    verify_hybrid_qa_output,
    verify_structured_qa_output,
)
from app.qa.schemas import (
    AnswerMode,
    CitationItem,
    ConversationSummary,
    MessageItem,
    QueryBody,
    QueryData,
)
from app.retrieval.hybrid import (
    HybridRetrievalService,
    RetrievalFilters,
    RetrievalResult,
    RetrievedEvidence,
)

logger = get_logger(__name__)

TOTAL_QA_BUDGET_SECONDS = 25.0


class QAService:
    """Orchestrates private conversations, query rewrite, hybrid RAG, and dual verification."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        access_service: AccessService,
        gateway: ModelGatewayService,
        retrieval_service: HybridRetrievalService,
    ) -> None:
        self._session_factory = session_factory
        self._access = access_service
        self._gateway = gateway
        self._retrieval = retrieval_service

    async def _resolve_chat_profile(
        self,
        *,
        user_id: UUID,
        tenant_id: UUID,
        project_id: UUID,
    ) -> UUID:
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT chat_profile_id
                        FROM public.project_ai_settings
                        WHERE tenant_id = :tenant_id AND project_id = :project_id
                        """
                    ),
                    {"tenant_id": tenant_id, "project_id": project_id},
                )
            ).mappings().first()
        if row is not None:
            return UUID(str(row["chat_profile_id"]))
        return DEFAULT_CHAT_PROFILE_ID

    async def _load_existing_query_data(
        self,
        *,
        user_id: UUID,
        tenant_id: UUID,
        project_id: UUID,
        message_id: UUID,
    ) -> QueryData:
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            msg_row = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, conversation_id, status, content, model_revision,
                               prompt_version, retrieval_config_hash, degraded_mode
                        FROM public.messages
                        WHERE id = :msg_id
                        """
                    ),
                    {"msg_id": message_id},
                )
            ).mappings().first()
            if msg_row is None:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Referenced QA message not found",
                )
            src_rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT citation_label, document_id, version_id, chunk_id, version_no,
                               display_name, category, tags, effective_from, effective_to,
                               section_path, page_start, page_end, excerpt, source_state
                        FROM public.message_sources
                        WHERE message_id = :msg_id
                        ORDER BY citation_label ASC
                        """
                    ),
                    {"msg_id": message_id},
                )
            ).mappings().all()

        msg_status = str(msg_row["status"])
        citations: list[CitationItem] = []
        if msg_status != "source_withdrawn":
            citations = [
                CitationItem(
                    citation_label=str(r["citation_label"]),
                    document_id=UUID(str(r["document_id"])),
                    version_id=UUID(str(r["version_id"])),
                    chunk_id=UUID(str(r["chunk_id"])) if r["chunk_id"] else None,
                    version_no=int(r["version_no"]),
                    display_name=str(r["display_name"]),
                    category=str(r["category"]),
                    tags=list(r["tags"] or []),
                    effective_from=r["effective_from"],
                    effective_to=r["effective_to"],
                    section_path=str(r["section_path"] or ""),
                    page_start=int(r["page_start"]) if r["page_start"] is not None else None,
                    page_end=int(r["page_end"]) if r["page_end"] is not None else None,
                    excerpt=str(r["excerpt"]) if r["excerpt"] is not None else None,
                    source_state=r["source_state"],
                )
                for r in src_rows
            ]

        msg_status = str(msg_row["status"])
        prompt_ver = str(msg_row["prompt_version"] or PROMPT_VERSION)
        return QueryData(
            conversation_id=UUID(str(msg_row["conversation_id"])),
            message_id=UUID(str(msg_row["id"])),
            status=msg_row["status"],
            answer=None if msg_status == "source_withdrawn" else msg_row["content"],
            citations=citations,
            degraded_mode=msg_row["degraded_mode"],
            model_revision=msg_row["model_revision"],
            answer_source=resolve_answer_source(msg_status, prompt_ver),
            prompt_version=prompt_ver,
            retrieval_config_hash=str(msg_row["retrieval_config_hash"] or ""),
        )

    async def _load_kb_catalog(
        self,
        *,
        user_id: UUID,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Load active KB name and published document catalog within RLS boundary."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            kb_name_raw = (
                await uow.session.execute(
                    text("SELECT name FROM public.knowledge_bases WHERE id = :kb_id"),
                    {"kb_id": kb_id},
                )
            ).scalar_one_or_none()
            rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT d.id, d.title, dv.display_name, dv.version_no, dv.category, dv.tags
                        FROM public.documents d
                        JOIN public.document_versions dv ON dv.id = d.published_version_id
                        WHERE d.kb_id = :kb_id AND d.status = 'active'
                        ORDER BY dv.category ASC, d.title ASC
                        LIMIT 30
                        """
                    ),
                    {"kb_id": kb_id},
                )
            ).mappings().all()
        kb_name = str(kb_name_raw or "当前知识库")
        docs = [dict(r) for r in rows]
        return kb_name, docs

    @staticmethod
    def _format_guide_or_catalog_answer(
        kb_name: str,
        docs: list[dict[str, Any]],
        *,
        is_greeting: bool,
        answer_mode: AnswerMode,
    ) -> str:
        """Format friendly onboarding greeting or published KB catalog summary."""
        mode_hint = (
            "当前处于 **严格合规模式**：仅依据已发布授权文档作答并附可溯源引用。"
            if answer_mode == "strict_kb"
            else (
                "当前处于 **智能混合模式**：优先依据授权文档引用作答，"
                "知识库未覆盖时将由大模型补充汽车业务通用建议。"
            )
        )
        if not docs:
            if is_greeting:
                return (
                    f"你好！我是 **AutoMind 企业级汽车业务智能助手**。\n\n"
                    f"当前知识库「**{kb_name}**」暂无已发布文档。"
                    "你可以先在「知识库与文档」页面上传并发布业务制度；"
                    f"{mode_hint}\n\n"
                    "若希望直接咨询汽车行业通用问题（如评估方法、过户流程、车商运营话术等），"
                    "可切换上方问答模式为 **智能混合**。"
                )
            return (
                f"当前知识库「**{kb_name}**」暂无已发布的授权文档。\n\n"
                f"{mode_hint}\n"
                "建议先上传并发布文档，或切换为 **智能混合** 模式以获取通用汽车业务知识支持。"
            )

        sample_prompts = [
            f"「{docs[0]['display_name']}」的核心规定或要点是什么？",
            "这个知识库有哪些文档？",
        ]
        if len(docs) >= 2:
            sample_prompts.insert(1, f"请总结「{docs[1]['display_name']}」的主要要求。")

        if is_greeting:
            top_names = "、".join(f"《{d['display_name']}》" for d in docs[:6])
            more_suffix = (
                f" 等共 **{len(docs)}** 份已发布文档"
                if len(docs) > 6
                else f"（共 **{len(docs)}** 份已发布文档）"
            )
            samples_md = "\n".join(f"- {q}" for q in sample_prompts[:3])
            return (
                f"你好！我是 **AutoMind 企业级汽车业务智能助手**。\n\n"
                f"当前所在知识库为「**{kb_name}**」，已收录 {top_names}{more_suffix}。\n"
                f"{mode_hint}\n\n"
                f"你可以直接问我：\n{samples_md}"
            )

        grouped: dict[str, list[dict[str, Any]]] = {}
        for d in docs:
            cat = str(d.get("category") or "general")
            grouped.setdefault(cat, []).append(d)

        lines = [
            f"当前知识库「**{kb_name}**」已发布 **{len(docs)}** 份授权业务文档：",
            "",
        ]
        for cat, items in grouped.items():
            lines.append(f"**[{cat}]**")
            for item in items:
                tags_list = list(item.get("tags") or [])
                tags_str = (
                    f"（标签：{', '.join(str(t) for t in tags_list[:4])}）"
                    if tags_list
                    else ""
                )
                lines.append(
                    f"- 《{item['display_name']}》 · v{item['version_no']}{tags_str}"
                )
            lines.append("")

        lines.append(mode_hint)
        lines.append(
            "你可以围绕上述任意文档细节提问；若需要行业通用经验补充，"
            "可将问答模式切换为 **智能混合**。"
        )
        return "\n".join(lines).strip()

    async def _verify_live_sources_unchanged(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        snapshot: dict[UUID, UUID],
    ) -> Literal["ok", "upgraded", "withdrawn"]:
        if not snapshot:
            return "ok"
        doc_ids = list(snapshot.keys())
        async with ScopedUnitOfWork(
            self._session_factory,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, status, published_version_id
                        FROM public.documents
                        WHERE id = ANY(CAST(:doc_ids AS uuid[]))
                        """
                    ),
                    {"doc_ids": doc_ids},
                )
            ).mappings().all()

        by_doc = {UUID(str(r["id"])): r for r in rows}
        upgraded = False
        for doc_id, expected_ver in snapshot.items():
            row = by_doc.get(doc_id)
            if row is None or str(row["status"]) != "active" or row["published_version_id"] is None:
                return "withdrawn"
            if UUID(str(row["published_version_id"])) != expected_ver:
                upgraded = True
        return "upgraded" if upgraded else "ok"

    async def query(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        idempotency_key: str,
        body: QueryBody,
        request_id: str,
        on_stage: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> QueryData:
        """Execute verified RAG QA with rewrite dependency tracking and dual auth check."""
        async def _emit(stage: str, **meta: Any) -> None:
            if on_stage is not None:
                await on_stage(stage, meta)

        started = time.monotonic()
        deadline = started + TOTAL_QA_BUDGET_SECONDS
        req_hash = compute_request_hash(
            {
                "kb_id": str(kb_id),
                "conversation_id": str(body.conversation_id) if body.conversation_id else None,
                "question": body.question,
                "category": body.filters.category,
                "tags": sorted(body.filters.tags),
                "effective_at": (
                    body.filters.effective_at.isoformat() if body.filters.effective_at else None
                ),
                "include_expired": body.filters.include_expired,
                "top_k": body.top_k,
                "answer_mode": body.answer_mode,
            }
        )

        # 1. Check completed idempotency replay before model calls (never storing plaintext text)
        history_turns: list[tuple[str, str]] = []
        rewrite_dep_ids: list[UUID] = []
        conv_id = body.conversation_id
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            existing_idem = (
                await uow.session.execute(
                    text(
                        """
                        SELECT request_hash, state, resource_ref_id
                        FROM public.idempotency_records
                        WHERE scope_level = 'project'
                          AND tenant_id = :tenant_id
                          AND project_id = :project_id
                          AND actor_id = :actor_id
                          AND operation = 'qa.query'
                          AND resource_key = :resource_key
                          AND idempotency_key = :idempotency_key
                        """
                    ),
                    {
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "actor_id": ctx.user_id,
                        "resource_key": f"kb:{kb_id}",
                        "idempotency_key": idempotency_key,
                    },
                )
            ).mappings().first()

            if existing_idem is not None:
                if str(existing_idem["request_hash"]) != req_hash:
                    raise AppError(
                        status_code=409,
                        code="IDEMPOTENCY_CONFLICT",
                        message="Idempotency-Key reused with different question payload",
                    )
                if str(existing_idem["state"]) == "processing":
                    raise AppError(
                        status_code=409,
                        code="REQUEST_IN_PROGRESS",
                        message="A query with this Idempotency-Key is currently executing",
                    )
                return await self._load_existing_query_data(
                    user_id=ctx.user_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    message_id=UUID(str(existing_idem["resource_ref_id"])),
                )

            kb_exists = (
                await uow.session.execute(
                    text(
                        "SELECT 1 FROM public.knowledge_bases "
                        "WHERE id = :kb_id AND status = 'active'"
                    ),
                    {"kb_id": kb_id},
                )
            ).scalar_one_or_none()
            if kb_exists is None:
                raise AppError(
                    status_code=404,
                    code="KB_NOT_FOUND",
                    message="Knowledge base not found",
                )

            if conv_id is not None:
                conv_row = (
                    await uow.session.execute(
                        text(
                            "SELECT id, kb_id FROM public.conversations WHERE id = :conv_id"
                        ),
                        {"conv_id": conv_id},
                    )
                ).mappings().first()
                if conv_row is None or UUID(str(conv_row["kb_id"])) != kb_id:
                    raise AppError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Conversation not found",
                    )
                prev_msgs = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT id, role, content
                            FROM public.messages
                            WHERE conversation_id = :conv_id
                              AND status = 'active'
                              AND content IS NOT NULL
                            ORDER BY created_at DESC,
                                     CASE WHEN role = 'assistant' THEN 0 ELSE 1 END ASC,
                                     id DESC
                            LIMIT 4
                            """
                        ),
                        {"conv_id": conv_id},
                    )
                ).mappings().all()
                for m in reversed(prev_msgs):
                    history_turns.append((str(m["role"]), str(m["content"])))
                    rewrite_dep_ids.append(UUID(str(m["id"])))

        chat_profile_id = await self._resolve_chat_profile(
            user_id=ctx.user_id, tenant_id=tenant_id, project_id=project_id
        )
        scope = ProjectScope(
            tenant_id=tenant_id,
            project_id=project_id,
            user_id=ctx.user_id,
            permissions=ctx.permissions,
        )

        # 2. Pre-call live auth verification + greeting/catalog fast-path or RAG flow
        await _emit("auth_check", label="正在核验实时权限...")
        await self._access.verify_realtime_context(
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            tenant_id=tenant_id,
            project_id=project_id,
        )

        final_status: str = "insufficient_evidence"
        final_answer: str = "当前已授权知识库中缺少足够依据，无法确认答案。"
        cited_evidences: list[RetrievedEvidence] = []
        retrieval_res: RetrievalResult | None = None
        model_revision: str | None = None
        prompt_version_used: str = PROMPT_VERSION
        retrieval_config_hash: str = "catalog_v1"
        degraded_mode: str | None = None
        generation_id_str: str = "none"

        is_injection = contains_prompt_injection_attack(body.question)
        if not is_injection and (
            is_greeting_question(body.question) or is_kb_overview_question(body.question)
        ):
            is_greet = is_greeting_question(body.question)
            await _emit("retrieval", label="正在读取当前知识库授权目录...")
            kb_name, catalog_docs = await self._load_kb_catalog(
                user_id=ctx.user_id,
                tenant_id=tenant_id,
                project_id=project_id,
                kb_id=kb_id,
            )
            final_status = "active"
            final_answer = self._format_guide_or_catalog_answer(
                kb_name,
                catalog_docs,
                is_greeting=is_greet,
                answer_mode=body.answer_mode,
            )
            prompt_version_used = PROMPT_VERSION_GUIDE if is_greet else PROMPT_VERSION_CATALOG
            await _emit("verify", label="正在核验实时权限与目录一致性...")
            await self._access.verify_realtime_context(
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                tenant_id=tenant_id,
                project_id=project_id,
            )
        else:
            call_seq = 1
            effective_query = body.question
            if history_turns and not is_injection:
                await _emit("rewrite", label="正在解析多轮对话指代...")
                rw_started = time.monotonic()
                remaining = max(1.0, deadline - time.monotonic())
                rewrite_gen = await self._gateway.generate_chat(
                    scope=scope,
                    profile_id=chat_profile_id,
                    request_id=request_id,
                    call_seq=call_seq,
                    messages=build_rewrite_messages(
                        history_turns=history_turns,
                        current_question=body.question,
                    ),
                    max_output_tokens=160,
                    call_kind="rewrite",
                    timeout_seconds=min(8.0, remaining),
                )
                record_qa_stage("rewrite", max(0.0, time.monotonic() - rw_started))
                call_seq += 1
                rw_data = extract_json_object(rewrite_gen.text)
                if rw_data is not None:
                    rw_q = str(rw_data.get("rewritten_query") or "").strip()
                    if rw_q:
                        effective_query = rw_q
                else:
                    effective_query = body.question

            # 3. Execute retrieval + guarded generation (with 1x auto-retry on concurrent upgrade)
            filters = RetrievalFilters(
                category=body.filters.category,
                tags=tuple(body.filters.tags),
                effective_at=body.filters.effective_at,
                include_expired=body.filters.include_expired,
            )

            kb_name = ""
            catalog_docs = []
            if body.answer_mode == "hybrid" and not is_injection:
                kb_name, catalog_docs = await self._load_kb_catalog(
                    user_id=ctx.user_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    kb_id=kb_id,
                )

            for attempt in range(2):
                await _emit("retrieval", label="正在混合检索授权知识库...")
                ret_started = time.monotonic()
                remaining = max(1.0, deadline - time.monotonic())
                retrieval_res = await self._retrieval.retrieve(
                    scope=scope,
                    kb_id=kb_id,
                    query=effective_query,
                    request_id=request_id,
                    call_seq_start=call_seq,
                    filters=filters,
                    top_k=body.top_k,
                )
                record_qa_stage("retrieval", max(0.0, time.monotonic() - ret_started))
                retrieval_config_hash = retrieval_res.retrieval_config_hash
                degraded_mode = retrieval_res.degraded_mode
                generation_id_str = str(retrieval_res.active_generation_id)
                await _emit(
                    "retrieval_done",
                    label="已完成知识库双路召回与重排",
                    returned_hits=len(retrieval_res.evidences),
                    degraded_mode=retrieval_res.degraded_mode,
                )
                call_seq += 2

                if is_injection:
                    final_status = "insufficient_evidence"
                    final_answer = "检测到潜在提示词注入或越权指令，请求已被安全策略拒绝。"
                    cited_evidences = []
                    prompt_version_used = PROMPT_VERSION
                elif not retrieval_res.evidences:
                    if body.answer_mode == "hybrid":
                        await _emit(
                            "generate",
                            label="知识库未命中，正在使用大模型汽车通用知识补充回答...",
                        )
                        gen_started = time.monotonic()
                        remaining = max(1.0, deadline - time.monotonic())
                        chat_gen = await self._gateway.generate_chat(
                            scope=scope,
                            profile_id=chat_profile_id,
                            request_id=request_id,
                            call_seq=call_seq,
                            messages=build_general_automotive_messages(
                                question=effective_query,
                                kb_name=kb_name,
                                catalog_titles=[str(d["display_name"]) for d in catalog_docs],
                            ),
                            max_output_tokens=1000,
                            call_kind="chat",
                            timeout_seconds=min(20.0, remaining),
                        )
                        record_qa_stage("generate", max(0.0, time.monotonic() - gen_started))
                        call_seq += 1
                        model_revision = chat_gen.model_revision
                        final_status, final_answer, cited_evidences, prompt_version_used = (
                            verify_hybrid_qa_output(raw_text=chat_gen.text, evidences=())
                        )
                    else:
                        final_status = "insufficient_evidence"
                        final_answer = "当前已授权知识库中未检索到支持依据，无法回答。"
                        cited_evidences = []
                        prompt_version_used = PROMPT_VERSION
                else:
                    await _emit("generate", label="正在生成基于证据的回答...")
                    gen_started = time.monotonic()
                    remaining = max(1.0, deadline - time.monotonic())
                    if body.answer_mode == "hybrid":
                        qa_messages = build_hybrid_qa_messages(
                            question=effective_query,
                            evidences=retrieval_res.evidences,
                            kb_name=kb_name,
                        )
                        max_tokens = 1000
                    else:
                        qa_messages = build_qa_messages(
                            question=effective_query,
                            evidences=retrieval_res.evidences,
                        )
                        max_tokens = 600
                    chat_gen = await self._gateway.generate_chat(
                        scope=scope,
                        profile_id=chat_profile_id,
                        request_id=request_id,
                        call_seq=call_seq,
                        messages=qa_messages,
                        max_output_tokens=max_tokens,
                        call_kind="chat",
                        timeout_seconds=min(20.0, remaining),
                    )
                    record_qa_stage("generate", max(0.0, time.monotonic() - gen_started))
                    call_seq += 1
                    model_revision = chat_gen.model_revision
                    if body.answer_mode == "hybrid":
                        final_status, final_answer, cited_evidences, prompt_version_used = (
                            verify_hybrid_qa_output(
                                raw_text=chat_gen.text,
                                evidences=retrieval_res.evidences,
                            )
                        )
                    else:
                        final_status, final_answer, cited_evidences = verify_structured_qa_output(
                            raw_text=chat_gen.text,
                            evidences=retrieval_res.evidences,
                        )
                        prompt_version_used = PROMPT_VERSION

                # 4. Post-model SECOND-STAGE real-time revocation & version consistency check!
                await _emit("verify", label="正在二次鉴权与核验引用证据...")
                await self._access.verify_realtime_context(
                    user_id=ctx.user_id,
                    session_id=ctx.session_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                )

                cited_snapshot = {ev.document_id: ev.version_id for ev in cited_evidences}
                live_state = await self._verify_live_sources_unchanged(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    snapshot=cited_snapshot,
                )
                if live_state == "ok":
                    break
                if live_state == "upgraded" and attempt == 0:
                    continue
                raise AppError(
                    status_code=409,
                    code="SOURCE_CHANGED",
                    message=(
                        "Referenced knowledge sources were modified or withdrawn; "
                        "please re-query"
                    ),
                )

        assistant_msg_id = uuid4()
        user_msg_id = uuid4()
        new_conv_id = conv_id or uuid4()

        # 5. Persist messages + citations + idempotency in scoped transaction
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            idem_id, hit = await acquire_idempotency_slot(
                uow.session,
                scope_level="project",
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=ctx.user_id,
                operation="qa.query",
                resource_key=f"kb:{kb_id}",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                return await self._load_existing_query_data(
                    user_id=ctx.user_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    message_id=hit.resource_ref_id,
                )

            if conv_id is None:
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.conversations (
                            id, tenant_id, project_id, kb_id, owner_user_id, session_type, title
                        ) VALUES (
                            :id, :tenant_id, :project_id, :kb_id, :owner_user_id, 'kb_rag', :title
                        )
                        """
                    ),
                    {
                        "id": new_conv_id,
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "kb_id": kb_id,
                        "owner_user_id": ctx.user_id,
                        "title": body.question[:80],
                    },
                )
            else:
                await uow.session.execute(
                    text("UPDATE public.conversations SET updated_at = now() WHERE id = :id"),
                    {"id": new_conv_id},
                )

            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.messages (
                        id, tenant_id, project_id, conversation_id, owner_user_id,
                        role, status, content, rewrite_dependency_message_ids, request_id,
                        created_at
                    ) VALUES (
                        :id, :tenant_id, :project_id, :conv_id, :owner_user_id,
                        'user', 'active', :content, CAST(:deps AS uuid[]), :request_id,
                        clock_timestamp()
                    )
                    """
                ),
                {
                    "id": user_msg_id,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "conv_id": new_conv_id,
                    "owner_user_id": ctx.user_id,
                    "content": body.question,
                    "deps": rewrite_dep_ids,
                    "request_id": request_id,
                },
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.messages (
                        id, tenant_id, project_id, conversation_id, owner_user_id,
                        role, status, content, rewrite_dependency_message_ids,
                        model_revision, prompt_version, retrieval_config_hash,
                        degraded_mode, request_id, created_at
                    ) VALUES (
                        :id, :tenant_id, :project_id, :conv_id, :owner_user_id,
                        'assistant', :status, :content, CAST(:deps AS uuid[]),
                        :model_revision, :prompt_version, :retrieval_config_hash,
                        :degraded_mode, :request_id, clock_timestamp()
                    )
                    """
                ),
                {
                    "id": assistant_msg_id,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "conv_id": new_conv_id,
                    "owner_user_id": ctx.user_id,
                    "status": final_status,
                    "content": final_answer,
                    "deps": rewrite_dep_ids,
                    "model_revision": model_revision,
                    "prompt_version": prompt_version_used,
                    "retrieval_config_hash": retrieval_config_hash,
                    "degraded_mode": degraded_mode,
                    "request_id": request_id,
                },
            )

            if final_status == "insufficient_evidence" and not is_injection:
                await record_gap(uow.session, kb_id, body.question)

            citations_out: list[CitationItem] = []
            for ev in cited_evidences:
                excerpt = ev.content[:300]
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.message_sources (
                            id, tenant_id, project_id, conversation_id, owner_user_id,
                            message_id, citation_label, document_id, version_id, chunk_id,
                            version_no, page_start, page_end, section_path,
                            display_name, category, tags, effective_from, effective_to,
                            excerpt, source_state
                        ) VALUES (
                            :id, :tenant_id, :project_id, :conv_id, :owner_user_id,
                            :msg_id, :label, :doc_id, :ver_id, :chunk_id,
                            :ver_no, :page_start, :page_end, :section_path,
                            :display_name, :category, CAST(:tags AS text[]),
                            :effective_from, :effective_to, :excerpt, 'active'
                        )
                        """
                    ),
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_id,
                        "project_id": project_id,
                        "conv_id": new_conv_id,
                        "owner_user_id": ctx.user_id,
                        "msg_id": assistant_msg_id,
                        "label": ev.citation_label,
                        "doc_id": ev.document_id,
                        "ver_id": ev.version_id,
                        "chunk_id": ev.chunk_id,
                        "ver_no": ev.version_no,
                        "page_start": ev.page_start,
                        "page_end": ev.page_end,
                        "section_path": ev.section_path,
                        "display_name": ev.display_name,
                        "category": ev.category,
                        "tags": list(ev.tags),
                        "effective_from": ev.effective_from,
                        "effective_to": ev.effective_to,
                        "excerpt": excerpt,
                    },
                )
                citations_out.append(
                    CitationItem(
                        citation_label=ev.citation_label,
                        document_id=ev.document_id,
                        version_id=ev.version_id,
                        chunk_id=ev.chunk_id,
                        version_no=ev.version_no,
                        display_name=ev.display_name,
                        category=ev.category,
                        tags=list(ev.tags),
                        effective_from=ev.effective_from,
                        effective_to=ev.effective_to,
                        section_path=ev.section_path,
                        page_start=ev.page_start,
                        page_end=ev.page_end,
                        excerpt=excerpt,
                        source_state="active",
                    )
                )

            assert idem_id is not None
            await complete_idempotency_slot(
                uow.session,
                record_id=idem_id,
                status_code=200,
                resource_ref_type="qa_message",
                resource_ref_id=assistant_msg_id,
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.audit_events (
                        tenant_id, project_id, actor_id, action,
                        resource_type, resource_id, result, request_id, metadata_json
                    ) VALUES (
                        :tenant_id, :project_id, :actor_id, 'qa.queried',
                        'conversation', :conv_id, 'succeeded', :request_id,
                        CAST(:metadata_json AS jsonb)
                    )
                    """
                ),
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "actor_id": ctx.user_id,
                    "conv_id": new_conv_id,
                    "request_id": request_id,
                    "metadata_json": json.dumps(
                        {
                            "message_id": str(assistant_msg_id),
                            "status": final_status,
                            "citation_count": len(citations_out),
                            "prompt_version": prompt_version_used,
                        }
                    ),
                },
            )

        elapsed_sec = max(0.0, time.monotonic() - started)
        record_qa_stage("total", elapsed_sec)
        record_qa_outcome(final_status)
        elapsed_ms = max(1, int(elapsed_sec * 1000))
        # Strict zero-body telemetry log: never log raw question, rewritten query, or answer
        logger.info(
            "qa_query_completed",
            request_id=request_id,
            kb_id=str(kb_id),
            generation_id=generation_id_str,
            status=final_status,
            citation_count=len(citations_out),
            prompt_version=prompt_version_used,
            retrieval_config_hash=retrieval_config_hash,
            degraded_mode=degraded_mode,
            duration_ms=elapsed_ms,
        )

        return QueryData(
            conversation_id=new_conv_id,
            message_id=assistant_msg_id,
            status=final_status,  # type: ignore[arg-type]
            answer=final_answer,
            citations=citations_out,
            degraded_mode=degraded_mode,
            model_revision=model_revision,
            answer_source=resolve_answer_source(final_status, prompt_version_used),
            prompt_version=prompt_version_used,
            retrieval_config_hash=retrieval_config_hash,
        )

    async def list_conversations(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        page_size: int = 50,
    ) -> Page[ConversationSummary]:
        """List private conversations belonging strictly to ctx.user_id."""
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
                        SELECT id, kb_id, session_type, title, created_at, updated_at
                        FROM public.conversations
                        WHERE kb_id = :kb_id
                        ORDER BY updated_at DESC, id DESC
                        LIMIT :limit
                        """
                    ),
                    {"kb_id": kb_id, "limit": page_size},
                )
            ).mappings().all()

        return Page(
            items=[
                ConversationSummary(
                    id=UUID(str(r["id"])),
                    kb_id=UUID(str(r["kb_id"])),
                    session_type=str(r["session_type"]),
                    title=str(r["title"]),
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ],
            next_cursor=None,
        )

    async def list_conversation_messages(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        project_id: UUID,
        kb_id: UUID,
        conversation_id: UUID,
    ) -> Page[MessageItem]:
        """List messages for owner-private conversation, hiding source_withdrawn entries."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
            project_id=project_id,
        ) as uow:
            conv_row = (
                await uow.session.execute(
                    text(
                        "SELECT id FROM public.conversations WHERE id = :conv_id AND kb_id = :kb_id"
                    ),
                    {"conv_id": conversation_id, "kb_id": kb_id},
                )
            ).scalar_one_or_none()
            if conv_row is None:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Conversation not found",
                )

            msg_rows = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, conversation_id, role, status, content,
                               degraded_mode, model_revision, prompt_version, created_at
                        FROM public.messages
                        WHERE conversation_id = :conv_id
                        ORDER BY created_at ASC,
                                 CASE WHEN role = 'user' THEN 0 ELSE 1 END ASC,
                                 id ASC
                        """
                    ),
                    {"conv_id": conversation_id},
                )
            ).mappings().all()

            msg_ids = [UUID(str(r["id"])) for r in msg_rows]
            src_by_msg: dict[UUID, list[CitationItem]] = {}
            if msg_ids:
                src_rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT message_id, citation_label, document_id, version_id, chunk_id,
                                   version_no, display_name, category, tags,
                                   effective_from, effective_to, section_path,
                                   page_start, page_end, excerpt, source_state
                            FROM public.message_sources
                            WHERE message_id = ANY(CAST(:msg_ids AS uuid[]))
                            ORDER BY citation_label ASC
                            """
                        ),
                        {"msg_ids": msg_ids},
                    )
                ).mappings().all()
                for s in src_rows:
                    mid = UUID(str(s["message_id"]))
                    src_by_msg.setdefault(mid, []).append(
                        CitationItem(
                            citation_label=str(s["citation_label"]),
                            document_id=UUID(str(s["document_id"])),
                            version_id=UUID(str(s["version_id"])),
                            chunk_id=UUID(str(s["chunk_id"])) if s["chunk_id"] else None,
                            version_no=int(s["version_no"]),
                            display_name=str(s["display_name"]),
                            category=str(s["category"]),
                            tags=list(s["tags"] or []),
                            effective_from=s["effective_from"],
                            effective_to=s["effective_to"],
                            section_path=str(s["section_path"] or ""),
                            page_start=(
                                int(s["page_start"]) if s["page_start"] is not None else None
                            ),
                            page_end=int(s["page_end"]) if s["page_end"] is not None else None,
                            excerpt=str(s["excerpt"]) if s["excerpt"] is not None else None,
                            source_state=s["source_state"],
                        )
                    )

        items: list[MessageItem] = []
        for r in msg_rows:
            mid = UUID(str(r["id"]))
            msg_status = str(r["status"])
            prompt_ver = str(r["prompt_version"]) if r["prompt_version"] else None
            is_withdrawn = msg_status == "source_withdrawn"
            items.append(
                MessageItem(
                    id=mid,
                    conversation_id=UUID(str(r["conversation_id"])),
                    role=r["role"],
                    status=r["status"],
                    content=None if is_withdrawn else r["content"],
                    citations=[] if is_withdrawn else src_by_msg.get(mid, []),
                    degraded_mode=r["degraded_mode"],
                    model_revision=r["model_revision"],
                    answer_source=resolve_answer_source(msg_status, prompt_ver),
                    created_at=r["created_at"],
                )
            )
        return Page(items=items, next_cursor=None)
