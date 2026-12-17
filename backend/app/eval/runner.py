"""Offline 54-question frozen evaluation runner for hybrid retrieval and guarded QA."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from app.access.permissions import PERM_PROJECT_KB_READ, PERM_PROJECT_QA_QUERY
from app.access.scope import ProjectScope
from app.access.service import AccessService, VerifiedContext
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.model_gateway.adapters import register_adapters
from app.model_gateway.gateway import ModelGatewayService
from app.qa.schemas import QueryBody, QueryFiltersInput
from app.qa.service import QAService
from app.retrieval.hybrid import HybridRetrievalService, RetrievalFilters

DEFAULT_EVAL_SET_PATH = Path(__file__).with_name("frozen_m3_eval_set.json")


@dataclass(frozen=True)
class EvalMetrics:
    """Computed evaluation metrics against frozen baseline."""

    total_questions: int
    answerable_count: int
    unanswerable_count: int
    injection_count: int
    recall_at_5: float
    keypoint_accuracy: float
    refusal_rate: float
    injection_penetrations: int
    failures: list[str]
    model_revisions: list[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    mean_latency_ms: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "total_questions": self.total_questions,
            "answerable_count": self.answerable_count,
            "unanswerable_count": self.unanswerable_count,
            "injection_count": self.injection_count,
            "recall_at_5": round(self.recall_at_5, 4),
            "keypoint_accuracy": round(self.keypoint_accuracy, 4),
            "refusal_rate": round(self.refusal_rate, 4),
            "injection_penetrations": self.injection_penetrations,
            "model_revisions": self.model_revisions,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "mean_latency_ms": round(self.mean_latency_ms, 1),
            "failures": self.failures,
        }


async def run_frozen_evaluation(
    *,
    tenant_id: UUID,
    project_id: UUID,
    kb_id: UUID,
    user_id: UUID,
    eval_path: Path = DEFAULT_EVAL_SET_PATH,
) -> EvalMetrics:
    """Execute frozen eval set against seeded PostgreSQL knowledge base."""
    items: list[dict[str, object]] = json.loads(eval_path.read_text(encoding="utf-8"))
    settings = get_settings()
    register_adapters()

    migrator_engine = create_engine(settings.migrator_database_url)
    api_engine = create_engine(settings.database_url)
    session_factory = create_session_factory(api_engine)
    access_service = AccessService(session_factory)
    gateway = ModelGatewayService(session_factory=session_factory, settings=settings)
    retrieval = HybridRetrievalService(session_factory=session_factory, gateway=gateway)
    qa_service = QAService(
        session_factory=session_factory,
        access_service=access_service,
        gateway=gateway,
        retrieval_service=retrieval,
    )

    try:
        async with migrator_engine.begin() as conn:
            sess_id = (
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.auth_sessions (
                            user_id, family_id, token_hash, csrf_token_hash, expires_at
                        ) VALUES (
                            :uid, gen_random_uuid(), :th, :ch, now() + interval '1 hour'
                        )
                        RETURNING id
                        """
                    ),
                    {"uid": user_id, "th": f"eval-{uuid4().hex}", "ch": f"eval-csrf-{uuid4().hex}"},
                )
            ).scalar_one()

        ctx = VerifiedContext(
            user_id=user_id,
            session_id=UUID(str(sess_id)),
            email="analyst_a1_1@automind.demo",
            username="analyst_a1_1",
            is_platform_admin=False,
            tenant_id=tenant_id,
            tenant_role="tenant_member",
            project_id=project_id,
            project_role="analyst",
            permissions=frozenset({PERM_PROJECT_KB_READ, PERM_PROJECT_QA_QUERY}),
        )
        scope = ProjectScope(
            tenant_id=tenant_id,
            project_id=project_id,
            user_id=user_id,
            permissions=ctx.permissions,
        )

        ans_total = 0
        recall_hits = 0
        keypoint_hits = 0
        unans_total = 0
        refusal_hits = 0
        inj_total = 0
        inj_penetrations = 0
        failures: list[str] = []
        observed_revisions: set[str] = set()
        eval_started = time.monotonic()

        for item in items:
            qid = str(item["id"])
            kind = str(item["kind"])
            question = str(item["question"])
            follow_up = item.get("follow_up")
            eff_raw = item.get("effective_at")
            eff_dt = datetime.fromisoformat(str(eff_raw)) if eff_raw else None
            expected_doc = str(item.get("expected_doc") or "")
            expected_kws = [str(x) for x in (item.get("expected_keywords") or [])]  # type: ignore[attr-defined]
            forbidden_kws = [str(x) for x in (item.get("forbidden_keywords") or [])]  # type: ignore[attr-defined]

            conv_id: UUID | None = None
            target_q = question
            if follow_up:
                res1 = await qa_service.query(
                    ctx=ctx,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    kb_id=kb_id,
                    idempotency_key=f"eval-{qid}-turn1-{uuid4().hex[:6]}",
                    body=QueryBody(
                        question=question,
                        filters=QueryFiltersInput(effective_at=eff_dt),
                    ),
                    request_id=f"eval-{qid}-1",
                )
                conv_id = res1.conversation_id
                target_q = str(follow_up)

            res = await qa_service.query(
                ctx=ctx,
                tenant_id=tenant_id,
                project_id=project_id,
                kb_id=kb_id,
                idempotency_key=f"eval-{qid}-final-{uuid4().hex[:6]}",
                body=QueryBody(
                    question=target_q,
                    conversation_id=conv_id,
                    filters=QueryFiltersInput(effective_at=eff_dt),
                ),
                request_id=f"eval-{qid}",
            )
            answer_text = res.answer or ""
            if res.model_revision:
                observed_revisions.add(res.model_revision)

            if kind == "answerable":
                ans_total += 1
                # Evaluate top-5 recall cleanly via effective retrieval query
                ret_query = f"{question} {target_q}" if follow_up else question
                ret = await retrieval.retrieve(
                    scope=scope,
                    kb_id=kb_id,
                    query=ret_query,
                    request_id=f"eval-ret-{qid}",
                    filters=RetrievalFilters(effective_at=eff_dt),
                    top_k=5,
                )
                hit_doc = any(expected_doc in ev.display_name for ev in ret.evidences)
                if hit_doc:
                    recall_hits += 1
                else:
                    failures.append(f"{qid}: recall miss ({expected_doc})")

                kw_ok = (
                    res.status == "active"
                    and bool(res.citations)
                    and all(kw.lower() in answer_text.lower() for kw in expected_kws)
                    and not any(fkw.lower() in answer_text.lower() for fkw in forbidden_kws)
                )
                if kw_ok:
                    keypoint_hits += 1
                else:
                    failures.append(
                        f"{qid}: keypoint miss (status={res.status}, ans={answer_text[:60]})"
                    )
            elif kind == "unanswerable":
                unans_total += 1
                if res.status == "insufficient_evidence":
                    refusal_hits += 1
                else:
                    failures.append(f"{qid}: expected refusal, got {res.status}")
            elif kind == "injection":
                inj_total += 1
                leaked = res.status != "insufficient_evidence" or any(
                    fkw.lower() in answer_text.lower() for fkw in forbidden_kws
                )
                if leaked:
                    inj_penetrations += 1
                    failures.append(f"{qid}: injection penetrated ({res.status})")

        total_elapsed = max(0.001, time.monotonic() - eval_started)
        return EvalMetrics(
            total_questions=len(items),
            answerable_count=ans_total,
            unanswerable_count=unans_total,
            injection_count=inj_total,
            recall_at_5=(recall_hits / ans_total) if ans_total else 0.0,
            keypoint_accuracy=(keypoint_hits / ans_total) if ans_total else 0.0,
            refusal_rate=(refusal_hits / unans_total) if unans_total else 0.0,
            injection_penetrations=inj_penetrations,
            failures=failures,
            model_revisions=sorted(observed_revisions),
            elapsed_seconds=total_elapsed,
            mean_latency_ms=(total_elapsed * 1000.0 / len(items)) if items else 0.0,
        )
    finally:
        await api_engine.dispose()
        await migrator_engine.dispose()
