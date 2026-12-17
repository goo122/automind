"""M5.2 Scale Dataset (100k chunks), EXPLAIN Verification, and 20-VU + 2-Worker Load Test."""

from __future__ import annotations

import asyncio
import hashlib
import math
import statistics
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

import httpx
import typer
from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    PROJECT_A2_ID,
    PROJECT_B1_ID,
    PROJECT_B2_ID,
    TENANT_A_ID,
    TENANT_B_ID,
)
from app.core.config import get_settings
from app.core.db import create_engine

cli = typer.Typer(name="m5-load", help="M5 100k-chunk scale generator and 20-VU benchmark.")

DEFAULT_SPACE_ID = UUID("01930000-0000-7000-8000-000000000901")
SCALE_TITLE_PREFIX = "M5_SCALE_CORPUS_"

_PROJECTS: tuple[tuple[str, UUID, UUID, UUID], ...] = (
    ("A1", TENANT_A_ID, PROJECT_A1_ID, DEMO_USERS[3][0]),
    ("A2", TENANT_A_ID, PROJECT_A2_ID, DEMO_USERS[3][0]),
    ("B1", TENANT_B_ID, PROJECT_B1_ID, DEMO_USERS[9][0]),
    ("B2", TENANT_B_ID, PROJECT_B2_ID, DEMO_USERS[9][0]),
)


def _unit_vector_literals(count: int = 16, dim: int = 1024) -> list[str]:
    vectors: list[str] = []
    for k in range(count):
        raw = [math.sin((k + 1) * (i + 1) * 0.017) for i in range(dim)]
        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
        unit = [v / norm for v in raw]
        vectors.append("[" + ",".join(f"{v:.5f}" for v in unit) + "]")
    return vectors


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (len(sorted_vals) - 1) * pct
    low = math.floor(rank)
    high = min(len(sorted_vals) - 1, low + 1)
    frac = rank - low
    return sorted_vals[low] * (1.0 - frac) + sorted_vals[high] * frac


async def _populate_100k(target_chunks: int) -> dict[str, Any]:
    settings = get_settings()
    engine = create_engine(settings.migrator_database_url)
    started = time.monotonic()
    vecs = _unit_vector_literals(16, 1024)

    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
            current_total = int(
                (
                    await conn.execute(text("SELECT count(*) FROM public.document_chunks"))
                ).scalar_one()
            )
            needed = max(0, target_chunks - current_total)
            per_project = (needed + len(_PROJECTS) - 1) // len(_PROJECTS) if needed > 0 else 0

            scale_handles: list[tuple[str, UUID, UUID, UUID, UUID, UUID, UUID, UUID]] = []
            for code, tid, pid, actor_id in _PROJECTS:
                kb_row = (
                    (
                        await conn.execute(
                            text(
                                """
                            SELECT id, active_generation_id
                            FROM public.knowledge_bases
                            WHERE tenant_id = :tid AND project_id = :pid AND status = 'active'
                            ORDER BY created_at ASC
                            LIMIT 1
                            """
                            ),
                            {"tid": tid, "pid": pid},
                        )
                    )
                    .mappings()
                    .first()
                )

                if kb_row is None:
                    kb_id = uuid4()
                    gen_id = uuid4()
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.knowledge_bases (
                                id, tenant_id, project_id, name, description, status, created_by
                            ) VALUES (
                                :kb_id, :tid, :pid, :name, 'M5 pilot scale KB', 'active', :actor_id
                            )
                            """
                        ),
                        {
                            "kb_id": kb_id,
                            "tid": tid,
                            "pid": pid,
                            "name": f"试点知识库_{code}",
                            "actor_id": actor_id,
                        },
                    )
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.index_generations (
                                id, tenant_id, project_id, kb_id, generation_no,
                                embedding_space_id, status, activated_at
                            ) VALUES (
                                :gen_id, :tid, :pid, :kb_id, 1, :space_id, 'active', now()
                            )
                            """
                        ),
                        {
                            "gen_id": gen_id,
                            "tid": tid,
                            "pid": pid,
                            "kb_id": kb_id,
                            "space_id": DEFAULT_SPACE_ID,
                        },
                    )
                    await conn.execute(
                        text(
                            """
                            UPDATE public.knowledge_bases
                            SET active_generation_id = :gen_id
                            WHERE id = :kb_id
                            """
                        ),
                        {"gen_id": gen_id, "kb_id": kb_id},
                    )
                else:
                    kb_id = UUID(str(kb_row["id"]))
                    gen_id = UUID(str(kb_row["active_generation_id"]))

                title = f"{SCALE_TITLE_PREFIX}{code}"
                existing_doc = (
                    (
                        await conn.execute(
                            text(
                                """
                            SELECT id, published_version_id
                            FROM public.documents
                            WHERE tenant_id = :tid AND project_id = :pid AND title = :title
                            LIMIT 1
                            """
                            ),
                            {"tid": tid, "pid": pid, "title": title},
                        )
                    )
                    .mappings()
                    .first()
                )

                if existing_doc is None:
                    doc_id = uuid4()
                    ver_id = uuid4()
                    build_id = uuid4()
                    sha = hashlib.sha256(title.encode()).hexdigest()
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.documents (
                                id, tenant_id, project_id, kb_id, title, status,
                                latest_version_no, revision, created_by
                            ) VALUES (
                                :doc_id, :tid, :pid, :kb_id, :title, 'active', 1, 1, :actor_id
                            )
                            """
                        ),
                        {
                            "doc_id": doc_id,
                            "tid": tid,
                            "pid": pid,
                            "kb_id": kb_id,
                            "title": title,
                            "actor_id": actor_id,
                        },
                    )
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.document_versions (
                                id, tenant_id, project_id, kb_id, document_id, version_no,
                                filename, mime_type, size_bytes, checksum_sha256,
                                storage_key, storage_version_id, display_name, category, tags,
                                status, scan_status, published_at, created_by
                            ) VALUES (
                                :ver_id, :tid, :pid, :kb_id, :doc_id, 1,
                                :fname, 'text/markdown', 1024, :sha,
                                :skey, :svid, :title, 'scale_benchmark',
                                ARRAY['scale', :code]::text[],
                                'published', 'clean', now(), :actor_id
                            )
                            """
                        ),
                        {
                            "ver_id": ver_id,
                            "tid": tid,
                            "pid": pid,
                            "kb_id": kb_id,
                            "doc_id": doc_id,
                            "fname": f"{title}.md",
                            "sha": sha,
                            "skey": f"scale/{tid}/{pid}/{doc_id}/v1",
                            "svid": f"scale-ver-{code}",
                            "title": title,
                            "code": code,
                            "actor_id": actor_id,
                        },
                    )
                    await conn.execute(
                        text(
                            """
                            UPDATE public.documents
                            SET desired_version_id = :ver_id,
                                published_version_id = :ver_id
                            WHERE id = :doc_id
                            """
                        ),
                        {"ver_id": ver_id, "doc_id": doc_id},
                    )
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.document_builds (
                                id, tenant_id, project_id, kb_id, document_id, version_id,
                                generation_id, build_no, status, is_selected, chunk_count,
                                started_at, finished_at
                            ) VALUES (
                                :bid, :tid, :pid, :kb_id, :doc_id, :ver_id,
                                :gen_id, 1, 'published', true, 0, now(), now()
                            )
                            """
                        ),
                        {
                            "bid": build_id,
                            "tid": tid,
                            "pid": pid,
                            "kb_id": kb_id,
                            "doc_id": doc_id,
                            "ver_id": ver_id,
                            "gen_id": gen_id,
                        },
                    )
                else:
                    doc_id = UUID(str(existing_doc["id"]))
                    ver_id = UUID(str(existing_doc["published_version_id"]))
                    build_id = UUID(
                        str(
                            (
                                await conn.execute(
                                    text(
                                        """
                                        SELECT id FROM public.document_builds
                                        WHERE version_id = :ver_id AND is_selected = true
                                        LIMIT 1
                                        """
                                    ),
                                    {"ver_id": ver_id},
                                )
                            ).scalar_one()
                        )
                    )
                scale_handles.append((code, tid, pid, kb_id, doc_id, ver_id, gen_id, build_id))

            inserted_total = 0
            remaining = needed
            batch_size = 5000
            for code, tid, pid, kb_id, doc_id, ver_id, gen_id, build_id in scale_handles:
                if remaining <= 0:
                    break
                count_for_proj = min(per_project, remaining)
                max_idx = int(
                    (
                        await conn.execute(
                            text(
                                "SELECT COALESCE(MAX(chunk_index), -1) "
                                "FROM public.document_chunks WHERE build_id = :bid"
                            ),
                            {"bid": build_id},
                        )
                    ).scalar_one()
                )
                start_offset = max_idx + 1
                done_for_proj = 0
                while done_for_proj < count_for_proj:
                    step = min(batch_size, count_for_proj - done_for_proj)
                    s_idx = start_offset + done_for_proj
                    e_idx = s_idx + step - 1
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.document_chunks (
                                tenant_id, project_id, kb_id, document_id, version_id,
                                generation_id, build_id, chunk_index, page_start, page_end,
                                section_path, content, token_count, content_tsv,
                                embedding, embedding_space_id, embedding_dimension
                            )
                            SELECT
                                :tid, :pid, :kb_id, :doc_id, :ver_id,
                                :gen_id, :build_id, g.idx, 1, 1,
                                CAST(:code AS text) || ' 试点基线样本',
                                'M5试点压测语料[' || CAST(:code AS text)
                                    || '] 编号 #' || g.idx::text
                                    || ' 车型批次 ARCH-' || (g.idx % 100)::text
                                    || ' 规范说明与标准检修流程示例段落。',
                                42,
                                to_tsvector(
                                    'simple',
                                    CAST(:code AS text) || ' ARCH-' || (g.idx % 100)::text
                                    || ' 试点 压测 车型 检修 流程'
                                ),
                                CAST((CAST(:vecs AS text[]))[1 + (g.idx % 16)] AS vector),
                                :space_id,
                                1024
                            FROM generate_series(
                                CAST(:s_idx AS integer), CAST(:e_idx AS integer)
                            ) AS g(idx)
                            """
                        ),
                        {
                            "tid": tid,
                            "pid": pid,
                            "kb_id": kb_id,
                            "doc_id": doc_id,
                            "ver_id": ver_id,
                            "gen_id": gen_id,
                            "build_id": build_id,
                            "code": code,
                            "vecs": vecs,
                            "space_id": DEFAULT_SPACE_ID,
                            "s_idx": s_idx,
                            "e_idx": e_idx,
                        },
                    )
                    done_for_proj += step
                    inserted_total += step
                    remaining -= step

                await conn.execute(
                    text(
                        """
                        UPDATE public.document_builds
                        SET chunk_count = (
                            SELECT count(*) FROM public.document_chunks WHERE build_id = :bid
                        )
                        WHERE id = :bid
                        """
                    ),
                    {"bid": build_id},
                )

        # Refresh planner statistics outside transaction for accurate HNSW EXPLAIN plans
        async with engine.connect() as raw_conn:
            ac = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
            await ac.execute(text("ANALYZE public.document_chunks"))
            final_total = int(
                (await ac.execute(text("SELECT count(*) FROM public.document_chunks"))).scalar_one()
            )
        return {
            "status": "ok",
            "before_chunks": current_total,
            "inserted_chunks": inserted_total,
            "total_chunks": final_total,
            "elapsed_seconds": round(time.monotonic() - started, 2),
        }
    finally:
        await engine.dispose()


async def _cleanup_100k() -> dict[str, Any]:
    settings = get_settings()
    engine = create_engine(settings.migrator_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
            doc_rows = (
                (
                    await conn.execute(
                        text("SELECT id FROM public.documents WHERE title LIKE :prefix"),
                        {"prefix": f"{SCALE_TITLE_PREFIX}%"},
                    )
                )
                .mappings()
                .all()
            )
            doc_ids = [UUID(str(r["id"])) for r in doc_rows]
            if doc_ids:
                await conn.execute(
                    text(
                        "UPDATE public.documents "
                        "SET desired_version_id = NULL, published_version_id = NULL "
                        "WHERE id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": doc_ids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_chunks "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": doc_ids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_builds "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": doc_ids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_versions "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": doc_ids},
                )
                await conn.execute(
                    text("DELETE FROM public.documents WHERE id = ANY(CAST(:ids AS uuid[]))"),
                    {"ids": doc_ids},
                )

        async with engine.connect() as raw_conn:
            ac = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
            await ac.execute(text("ANALYZE public.document_chunks"))
            remaining = int(
                (await ac.execute(text("SELECT count(*) FROM public.document_chunks"))).scalar_one()
            )
        return {"status": "cleaned", "removed_docs": len(doc_ids), "remaining_chunks": remaining}
    finally:
        await engine.dispose()


async def _explain_100k() -> list[str]:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    qvec = _unit_vector_literals(1, 1024)[0]
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"),
                {"tid": str(TENANT_A_ID)},
            )
            await conn.execute(
                text("SELECT set_config('app.project_id', :pid, true)"),
                {"pid": str(PROJECT_A1_ID)},
            )
            await conn.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(DEMO_USERS[4][0])},
            )
            rows = (
                await conn.execute(
                    text(
                        """
                        EXPLAIN (ANALYZE, BUFFERS)
                        SELECT dc.id,
                               (dc.embedding::vector(1024) <=> CAST(:qvec AS vector(1024))) AS dist
                        FROM public.document_chunks AS dc
                        JOIN public.documents AS d ON d.id = dc.document_id
                        JOIN public.document_builds AS db ON db.id = dc.build_id
                        WHERE dc.embedding_space_id = :space_id
                          AND dc.embedding_dimension = 1024
                          AND d.status = 'active'
                          AND d.published_version_id = dc.version_id
                          AND db.is_selected = true
                        ORDER BY dist ASC
                        LIMIT 20
                        """
                    ),
                    {"qvec": qvec, "space_id": DEFAULT_SPACE_ID},
                )
            ).all()
            return [str(r[0]) for r in rows]
    finally:
        await engine.dispose()


async def _run_load(
    *,
    base_url: str,
    vus: int,
    workers: int,
    warmup_seconds: int,
    duration_seconds: int,
    simulated_delay_ms: int,
    out_path: Path,
) -> dict[str, Any]:
    import json

    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        # Login 4 real users spanning Tenant A (analysts + operator) and Tenant B (analyst + admin)
        async def _login_get_kb(email: str, tid: UUID, pid: UUID) -> tuple[str, UUID]:
            lr = await client.post(
                "/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD}
            )
            lr.raise_for_status()
            token = str(lr.json()["data"]["access_token"])
            kbr = await client.get(
                f"/api/v1/tenants/{tid}/projects/{pid}/knowledge-bases",
                headers={"Authorization": f"Bearer {token}"},
            )
            kbr.raise_for_status()
            kb_id = UUID(str(kbr.json()["data"]["items"][0]["id"]))
            return token, kb_id

        tok_a1, kb_a1 = await _login_get_kb(DEMO_USERS[4][1], TENANT_A_ID, PROJECT_A1_ID)
        tok_op_a1, _ = await _login_get_kb(DEMO_USERS[6][1], TENANT_A_ID, PROJECT_A1_ID)
        tok_b1, kb_b1 = await _login_get_kb(DEMO_USERS[10][1], TENANT_B_ID, PROJECT_B1_ID)

        # Raise daily budgets temporarily for load test
        mig_engine = create_engine(get_settings().migrator_database_url)
        try:
            async with mig_engine.begin() as conn:
                today = datetime.now(UTC).date()
                for tid in (TENANT_A_ID, TENANT_B_ID):
                    await conn.execute(
                        text(
                            """
                            INSERT INTO public.tenant_daily_budgets (
                                tenant_id, budget_date, limit_tokens, limit_cost_micro
                            ) VALUES (:tid, :bd, 200000000, 2000000000)
                            ON CONFLICT (tenant_id, budget_date) DO UPDATE
                            SET limit_tokens = 200000000,
                                limit_cost_micro = 2000000000
                            """
                        ),
                        {"tid": tid, "bd": today},
                    )
        finally:
            await mig_engine.dispose()

        read_latencies: list[float] = []
        qa_latencies: list[float] = []
        measured_qa_ids: list[str] = []
        failures: Counter[str] = Counter()
        qa_statuses: Counter[str] = Counter()
        qa_limits: Counter[str] = Counter()
        degraded: Counter[str] = Counter()
        worker_latencies: list[float] = []
        total_requests = 0
        failed_requests = 0
        leak_count = 0
        worker_uploads = 0
        worker_failures = 0

        warmup_end = time.monotonic() + warmup_seconds
        measure_end = warmup_end + duration_seconds

        qa_questions_a = (
            "AM-X7 2026款电池包和电机料号及质保周期是多少？",
            "买家拍卖成交后需要几天内支付全款？逾期违约金是多少？",
            "二手车168项查定检测中结构性事故车如何判定？",
        )
        qa_questions_b = ("华南渠道拍卖成交后几天内完成面签？支持跨大区调拨吗？",)

        async def vu_task(vu_idx: int) -> None:
            nonlocal total_requests, failed_requests, leak_count
            is_tenant_b = (vu_idx % 4) == 3
            token = tok_b1 if is_tenant_b else tok_a1
            tid = TENANT_B_ID if is_tenant_b else TENANT_A_ID
            pid = PROJECT_B1_ID if is_tenant_b else PROJECT_A1_ID
            kbid = kb_b1 if is_tenant_b else kb_a1
            headers = {"Authorization": f"Bearer {token}"}

            step = 0
            while time.monotonic() < measure_end:
                step += 1
                in_measure = time.monotonic() >= warmup_end
                if in_measure:
                    total_requests += 1
                op_mod = step % 10
                t0 = time.monotonic()
                try:
                    if op_mod < 7:
                        # 70% list/detail reads
                        if op_mod % 3 == 0:
                            r = await client.get(
                                f"/api/v1/tenants/{tid}/projects/{pid}/knowledge-bases/{kbid}/documents",
                                headers=headers,
                            )
                        elif op_mod % 3 == 1:
                            r = await client.get(
                                f"/api/v1/tenants/{tid}/projects/{pid}/knowledge-bases",
                                headers=headers,
                            )
                        else:
                            r = await client.get(
                                f"/api/v1/tenants/{tid}/projects/{pid}/knowledge-bases/{kbid}/conversations",
                                headers=headers,
                            )
                        elapsed_ms = (time.monotonic() - t0) * 1000.0
                        if in_measure:
                            if r.status_code >= 400:
                                failed_requests += 1
                                failures[f"list_http_{r.status_code}"] += 1
                            else:
                                read_latencies.append(elapsed_ms)
                    else:
                        # 30% QA queries
                        if simulated_delay_ms > 0:
                            await asyncio.sleep(simulated_delay_ms / 1000.0)
                        q_text = (
                            qa_questions_b[step % len(qa_questions_b)]
                            if is_tenant_b
                            else qa_questions_a[step % len(qa_questions_a)]
                        )
                        request_id = str(uuid4())
                        if in_measure:
                            measured_qa_ids.append(request_id)
                        r = await client.post(
                            f"/api/v1/tenants/{tid}/projects/{pid}/knowledge-bases/{kbid}/query",
                            headers={**headers, "Idempotency-Key": request_id, "X-Request-ID": request_id},
                            json={"question": q_text, "top_k": 5},
                        )
                        elapsed_ms = (time.monotonic() - t0) * 1000.0
                        if r.status_code == 429:
                            error = r.json()["error"]
                            phase = "measured" if in_measure else "warmup"
                            reason = error["code"]
                            if (error.get("details") or {}).get("reason") == "tenant_slots" or (
                                error.get("message", "").startswith("Tenant concurrency limit reached")
                            ):
                                reason = "tenant_slots"
                            qa_limits[f"{phase}_{reason}"] += 1
                        if in_measure:
                            if r.status_code >= 400:
                                failed_requests += 1
                                failures[f"qa_http_{r.status_code}"] += 1
                            else:
                                body_text = r.text
                                data = r.json()["data"]
                                qa_statuses[data["status"]] += 1
                                if data.get("degraded_mode"):
                                    degraded[data["degraded_mode"]] += 1
                                if is_tenant_b and "每日 800 元" in body_text:
                                    leak_count += 1
                                if (not is_tenant_b) and "成交车价的 5%" in body_text:
                                    leak_count += 1
                                qa_latencies.append(elapsed_ms)
                except Exception as exc:  # noqa: BLE001
                    if in_measure:
                        failed_requests += 1
                        failures[type(exc).__name__] += 1
                await asyncio.sleep(0.05)

        async def bg_ingestion_task(w_idx: int) -> None:
            nonlocal worker_uploads, worker_failures
            seq = 0
            while time.monotonic() < measure_end:
                seq += 1
                in_measure = time.monotonic() >= warmup_end
                t0 = time.monotonic()
                doc_title = f"M5_LOAD_INGEST_{w_idx}_{seq}_{uuid4().hex[:6]}"
                if in_measure:
                    worker_uploads += 1
                try:
                    up = await client.post(
                        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
                        f"/knowledge-bases/{kb_a1}/documents",
                        headers={
                            "Authorization": f"Bearer {tok_op_a1}",
                            "Idempotency-Key": str(uuid4()),
                        },
                        data={
                            "title": doc_title,
                            "display_name": doc_title,
                            "category": "load_test",
                        },
                        files={
                            "file": (
                                f"{doc_title}.md",
                                f"# {doc_title}\n\n并发压测导入文档内容样本 #{seq}。\n".encode(),
                                "text/markdown",
                            )
                        },
                    )
                    if up.status_code not in (200, 202):
                        if in_measure:
                            worker_failures += 1
                    else:
                        doc_id = up.json()["data"]["document"]["id"]
                        rev = up.json()["data"]["document"]["revision"]
                        job_id = up.json()["data"]["job"]["id"]
                        # Poll until worker container finishes processing, then withdraw test doc
                        for _ in range(30):
                            jr = await client.get(
                                f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{job_id}",
                                headers={"Authorization": f"Bearer {tok_op_a1}"},
                            )
                            if jr.status_code == 200 and jr.json()["data"]["status"] in {
                                "succeeded",
                                "failed",
                                "dead_letter",
                            }:
                                if in_measure and jr.json()["data"]["status"] != "succeeded":
                                    worker_failures += 1
                                break
                            await asyncio.sleep(0.5)
                        else:
                            if in_measure:
                                worker_failures += 1
                        # Clean up load doc via padmin_a1 token? Actually leave cleanup for end
                        _ = (doc_id, rev)
                        if in_measure:
                            worker_latencies.append((time.monotonic() - t0) * 1000.0)
                except Exception:  # noqa: BLE001
                    if in_measure:
                        worker_failures += 1
                await asyncio.sleep(1.0)

        t_start = time.monotonic()
        await asyncio.gather(
            *(vu_task(i) for i in range(vus)),
            *(bg_ingestion_task(w) for w in range(workers)),
        )
        measured_elapsed = max(0.001, duration_seconds)
        _ = t_start

        # Clean up any M5_LOAD_INGEST_* documents using migrator DB handle
        mig_engine = create_engine(get_settings().migrator_database_url)
        async with mig_engine.begin() as conn:
            await conn.execute(text("SET LOCAL app.is_platform_admin = 'true'"))
            ldocs = (
                (
                    await conn.execute(
                        text("SELECT id FROM public.documents WHERE title LIKE 'M5_LOAD_INGEST_%'")
                    )
                )
                .scalars()
                .all()
            )
            if ldocs:
                lids = [UUID(str(x)) for x in ldocs]
                await conn.execute(
                    text(
                        "UPDATE public.documents "
                        "SET desired_version_id = NULL, published_version_id = NULL "
                        "WHERE id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.purge_tasks "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_chunks "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_processing_jobs "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_builds "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text(
                        "DELETE FROM public.document_versions "
                        "WHERE document_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": lids},
                )
                await conn.execute(
                    text("DELETE FROM public.documents WHERE id = ANY(CAST(:ids AS uuid[]))"),
                    {"ids": lids},
                )

            chunk_count = int(
                (
                    await conn.execute(text("SELECT count(*) FROM public.document_chunks"))
                ).scalar_one()
            )
            usage_row = (
                (
                    await conn.execute(
                        text(
                            """
                        SELECT count(*) AS total_calls,
                               COALESCE(SUM(settled_tokens), 0) AS sum_tokens,
                               COALESCE(SUM(settled_cost_micro), 0) AS sum_cost_micro
                        FROM public.model_call_records
                        WHERE request_id = ANY(CAST(:ids AS text[]))
                        """
                    ), {"ids": measured_qa_ids}
                    )
                )
                .mappings()
                .one()
            )
        await mig_engine.dispose()

        read_sorted = sorted(read_latencies)
        qa_sorted = sorted(qa_latencies)
        qa_cnt = max(1, len(qa_sorted))
        total_calls = int(usage_row["total_calls"] or 0)
        sum_tokens = int(usage_row["sum_tokens"] or 0)
        sum_cost = int(usage_row["sum_cost_micro"] or 0)

        explain_lines = await _explain_100k()

        report = {
            "timestamp": datetime.now(UTC).isoformat(),
            "base_url": base_url,
            "vus": vus,
            "background_workers": workers,
            "warmup_seconds": warmup_seconds,
            "duration_seconds": duration_seconds,
            "simulated_external_delay_ms": simulated_delay_ms,
            "total_chunks_in_db": chunk_count,
            "total_requests": total_requests,
            "failed_requests": failed_requests,
            "failure_counts": dict(failures),
            "qa_statuses": dict(qa_statuses),
            "qa_limits": dict(qa_limits),
            "qa_degraded": dict(degraded),
            "availability_pct": round(
                ((total_requests - failed_requests) / max(1, total_requests)) * 100.0, 3
            ),
            "throughput_rps": round(total_requests / measured_elapsed, 2),
            "list_read": {
                "count": len(read_sorted),
                "p50_ms": round(_percentile(read_sorted, 0.50), 2),
                "p95_ms": round(_percentile(read_sorted, 0.95), 2),
                "p99_ms": round(_percentile(read_sorted, 0.99), 2),
                "mean_ms": round(statistics.mean(read_sorted), 2) if read_sorted else 0.0,
            },
            "qa_query": {
                "count": len(qa_sorted),
                "p50_ms": round(_percentile(qa_sorted, 0.50), 2),
                "p95_ms": round(_percentile(qa_sorted, 0.95), 2),
                "p99_ms": round(_percentile(qa_sorted, 0.99), 2),
                "mean_ms": round(statistics.mean(qa_sorted), 2) if qa_sorted else 0.0,
            },
            "background_ingestion": {
                "uploads": worker_uploads,
                "failures": worker_failures,
                "mean_end_to_end_ms": round(statistics.mean(worker_latencies), 2)
                if worker_latencies
                else 0.0,
            },
            "cross_tenant_leakage_count": leak_count,
            "model_accounting_window": {
                "measured_qa_attempts": len(measured_qa_ids),
                "total_model_calls": total_calls,
                "total_tokens": sum_tokens,
                "total_cost_micro": sum_cost,
                "estimated_tokens_per_100_qa": round((sum_tokens / qa_cnt) * 100.0, 1),
                "estimated_cost_micro_per_100_qa": round((sum_cost / qa_cnt) * 100.0, 1),
            },
            "explain_100k_plan": explain_lines,
        }

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report


@cli.command("populate-100k")
def cmd_populate_100k(
    target_chunks: Annotated[int, typer.Option("--target-chunks")] = 100000,
) -> None:
    """Populate synthetic automotive scale corpus to reach >=100,000 chunks across 4 projects."""
    import json

    res = asyncio.run(_populate_100k(target_chunks))
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


@cli.command("cleanup-100k")
def cmd_cleanup_100k() -> None:
    """Remove synthetic M5_SCALE_CORPUS_* documents while keeping M1-M3 seeded fixtures."""
    import json

    res = asyncio.run(_cleanup_100k())
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


@cli.command("run-load")
def cmd_run_load(
    base_url: Annotated[str, typer.Option("--base-url")] = "http://127.0.0.1:28000",
    vus: Annotated[int, typer.Option("--vus")] = 20,
    workers: Annotated[int, typer.Option("--workers")] = 2,
    warmup: Annotated[int, typer.Option("--warmup")] = 15,
    duration: Annotated[int, typer.Option("--duration")] = 60,
    simulated_delay_ms: Annotated[int, typer.Option("--simulated-delay-ms")] = 0,
    out: Annotated[Path, typer.Option("--out")] = Path("docs/pilot/artifacts/m5_load_results.json"),
) -> None:
    """Run 20-VU + 2-Worker mixed benchmark against live AutoMind API."""
    import json

    report = asyncio.run(
        _run_load(
            base_url=base_url,
            vus=vus,
            workers=workers,
            warmup_seconds=warmup,
            duration_seconds=duration,
            simulated_delay_ms=simulated_delay_ms,
            out_path=out,
        )
    )
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    cli()
