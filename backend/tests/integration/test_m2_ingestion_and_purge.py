"""Integration tests for M2 document upload, ingestion workers, fencing, and S3 permanent purge."""

from __future__ import annotations

import asyncio
import io
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import docx
import httpx
import pymupdf
import pytest
from botocore.exceptions import ClientError
from sqlalchemy import text

from app.cli.main import (
    DEMO_PASSWORD,
    DEMO_USERS,
    PROJECT_A1_ID,
    TENANT_A_ID,
    TENANT_B_ID,
    _seed_m1_fixtures,
)
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.storage import S3ObjectStorage
from app.ingestion.processor import IngestionWorker
from app.ingestion.purge import PurgeWorker
from app.knowledge.protocols import NoopMalwareScanner, ParsedBlock
from app.main import create_app
from app.model_gateway.fake_provider import FakeProvider

PADMIN_A1_EMAIL = DEMO_USERS[3][1]
ANALYST_A1_EMAIL = DEMO_USERS[4][1]
OPERATOR_A1_EMAIL = DEMO_USERS[6][1]
ANALYST_B1_EMAIL = DEMO_USERS[10][1]


def slow_hanging_parser(file_path: str, mime_type: str) -> list[ParsedBlock]:
    """Top-level picklable slow parser to verify hard subprocess timeout kill."""
    _ = (file_path, mime_type)
    time.sleep(6.0)
    return [
        ParsedBlock(
            content="never",
            page_start=1,
            page_end=1,
            section_path=None,
            is_table=False,
        )
    ]


@asynccontextmanager
async def _app_client(
    settings: Settings,
) -> AsyncIterator[tuple[httpx.AsyncClient, S3ObjectStorage, Any]]:
    app = create_app(settings)
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    await storage.ensure_versioned_bucket()
    worker_engine = create_engine(settings.worker_database_url)
    app_engine = create_engine(settings.database_url)
    app.state.db_engine = app_engine
    app.state.s3_storage = storage
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            yield client, storage, create_session_factory(worker_engine)
    finally:
        await app_engine.dispose()
        await worker_engine.dispose()


async def _login(client: httpx.AsyncClient, email: str, password: str = DEMO_PASSWORD) -> str:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return str(resp.json()["data"]["access_token"])


def _auth(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


def _make_text_pdf(lines: list[str]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 60
    for ln in lines:
        page.insert_text((50, y), ln, fontsize=11)
        y += 20
    return bytes(doc.tobytes())


def _make_short_precision_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 60), "AM-X7 220kW", fontsize=11)
    return bytes(doc.tobytes())


def _make_scanned_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400), False)
    pix.clear_with(235)
    page.insert_image(page.rect, pixmap=pix)
    return bytes(doc.tobytes())


def _make_docx_bytes(heading: str, para: str, rows: list[list[str]]) -> bytes:
    d = docx.Document()
    d.add_heading(heading, level=1)
    d.add_paragraph(para)
    tbl = d.add_table(rows=len(rows), cols=len(rows[0]))
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            tbl.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


async def _create_test_kb(
    client: httpx.AsyncClient,
    token: str,
    prefix: str,
) -> str:
    resp = await client.post(
        f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/knowledge-bases",
        headers=_auth(token, **{"Idempotency-Key": f"kb-{uuid4().hex}"}),
        json={"name": f"{prefix}-{uuid4().hex[:8]}", "description": "M2 integration test KB"},
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["data"]["id"])


async def _claim_specific_job(worker: IngestionWorker, target_job_id: UUID) -> Any:
    """Drain claim queue until target job is claimed, verifying ordering cleanly."""
    while True:
        claimed = await worker.claim_next_job(worker_id=f"worker-{target_job_id}", lease_seconds=60)
        if claimed is None:
            raise AssertionError(f"Target job {target_job_id} was never claimed")
        if claimed.job_id == target_job_id:
            return claimed


async def test_upload_validation_formats_and_table_header_repetition() -> None:
    """Verify size/magic guards, DOCX/PDF parsing, table header repetition, and scanned PDF."""
    settings = get_settings()
    await _seed_m1_fixtures()
    async with _app_client(settings) as (client, storage, worker_factory):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_EMAIL)

        kb_id = await _create_test_kb(client, padmin_tok, "fmt")
        base_url = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        upload_url = f"{base_url}/knowledge-bases/{kb_id}/documents"

        # Analyst cannot upload
        r_denied = await client.post(
            upload_url,
            headers=_auth(analyst_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("note.txt", b"hello world", "text/plain")},
        )
        assert r_denied.status_code == 403

        # 20 MiB + 1 byte -> 413
        oversized = b"x" * (20 * 1024 * 1024 + 1)
        r_big = await client.post(
            upload_url,
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("big.txt", oversized, "text/plain")},
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"]["code"] == "FILE_TOO_LARGE"

        # Invalid PDF magic -> 422
        r_bad_pdf = await client.post(
            upload_url,
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("bad.pdf", b"NOTAPDF_MAGIC", "application/pdf")},
        )
        assert r_bad_pdf.status_code == 422
        assert r_bad_pdf.json()["error"]["code"] == "INVALID_FILE_CONTENT"

        # Invalid extension -> 415
        r_ext = await client.post(
            upload_url,
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
        )
        assert r_ext.status_code == 415
        assert r_ext.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

        # Long Markdown table (>25 rows -> triggers split with small max_tokens)
        rows = "\n".join(
            f"| AM-X7-{i:02d} | AX7-PART-{i:03d} | {100 + i}元 |" for i in range(1, 26)
        )
        md_bytes = (
            "# AM-X7 配件表\n\n"
            "| 车型 | 料号 | 金额 |\n"
            "| --- | --- | --- |\n"
            f"{rows}\n"
        ).encode()
        r_md = await client.post(
            upload_url,
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("parts.md", md_bytes, "text/markdown")},
            data={"category": "vehicle_spec", "tags": "AM-X7,2026款"},
        )
        assert r_md.status_code == 202
        md_doc_id = UUID(r_md.json()["data"]["document"]["id"])
        md_ver_id = UUID(r_md.json()["data"]["version"]["id"])

        # Digital text PDF + short precision PDF + DOCX + scanned PDF
        for fname, mime, payload in (
            (
                "digital.pdf",
                "application/pdf",
                _make_text_pdf(["AutoMind Vehicle Handbook", "Delivery window is 3 workdays."]),
            ),
            (
                "short_precision.pdf",
                "application/pdf",
                _make_short_precision_pdf(),
            ),
            (
                "warranty.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                _make_docx_bytes(
                    "保修条款",
                    "动力总成享受8年或16万公里质保。",
                    [["部件", "质保期"], ["驱动电机", "8年/15万公里"]],
                ),
            ),
        ):
            res = await client.post(
                upload_url,
                headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
                files={"file": (fname, payload, mime)},
            )
            assert res.status_code == 202, res.text

        # Scanned PDF returns 202 on upload, fails asynchronously with SCANNED_PDF_UNSUPPORTED
        r_scan = await client.post(
            upload_url,
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("scanned.pdf", _make_scanned_pdf(), "application/pdf")},
        )
        assert r_scan.status_code == 202
        scan_job_id = r_scan.json()["data"]["job"]["id"]

        worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
            chunk_target_tokens=120,
            chunk_max_tokens=160,
            chunk_overlap_tokens=30,
        )
        while await worker.process_next_job(worker_id="test-w1"):
            pass

        # Verify repeated table header across split Markdown chunks
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.connect() as conn:
                md_chunks = (
                    await conn.execute(
                        text(
                            """
                            SELECT chunk_index, content
                            FROM public.document_chunks
                            WHERE document_id = :doc_id AND version_id = :ver_id
                            ORDER BY chunk_index ASC
                            """
                        ),
                        {"doc_id": md_doc_id, "ver_id": md_ver_id},
                    )
                ).mappings().all()
        finally:
            await migrator.dispose()

        table_chunks = [c for c in md_chunks if "| 料号 |" in str(c["content"])]
        assert len(table_chunks) >= 2
        for tc in table_chunks:
            lines = str(tc["content"]).splitlines()
            assert lines[0] == "| 车型 | 料号 | 金额 |"
            assert lines[1] == "| --- | --- | --- |"

        # Verify scanned PDF job failed asynchronously with exact code and can be retried
        r_scan_job = await client.get(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{scan_job_id}",
            headers=_auth(analyst_tok),
        )
        assert r_scan_job.status_code == 200
        assert r_scan_job.json()["data"]["status"] == "failed"
        assert r_scan_job.json()["data"]["error_code"] == "SCANNED_PDF_UNSUPPORTED"

        r_retry = await client.post(
            f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}/jobs/{scan_job_id}/retry",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
        )
        assert r_retry.status_code == 202
        assert r_retry.json()["data"]["status"] == "queued"
        while await worker.process_next_job(worker_id="test-w1"):
            pass


async def test_out_of_order_version_race_and_failed_v4_preserves_v3_snapshot() -> None:
    """v3 finishing before v2 must not be overwritten; v4 scanned PDF failure keeps v3."""
    settings = get_settings()
    await _seed_m1_fixtures()
    async with _app_client(settings) as (client, storage, worker_factory):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_EMAIL)
        kb_id = await _create_test_kb(client, padmin_tok, "race")

        # Drain any prior leftover jobs from other scenarios cleanly
        worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        while await worker.process_next_job(worker_id="drain"):
            pass

        base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        # Upload & publish v1
        r_v1 = await client.post(
            f"{base}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("manual.md", b"# Manual v1\n\nPenalty 100.\n", "text/markdown")},
            data={"display_name": "Manual v1", "category": "ops"},
        )
        assert r_v1.status_code == 202
        doc_id = r_v1.json()["data"]["document"]["id"]
        v1_id = r_v1.json()["data"]["version"]["id"]
        assert await worker.process_next_job(worker_id="w-v1") is True

        r_doc = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc.json()["data"]["published_version_id"] == v1_id
        rev_after_v1 = r_doc.json()["data"]["revision"]

        # Queue v2 then v3 concurrently before either runs
        r_v2 = await client.post(
            f"{base}/documents/{doc_id}/versions",
            headers=_auth(
                operator_tok,
                **{"If-Match": f'"{rev_after_v1}"', "Idempotency-Key": uuid4().hex},
            ),
            files={"file": ("manual.md", b"# Manual v2\n\nPenalty 200.\n", "text/markdown")},
            data={"display_name": "Manual v2", "category": "ops"},
        )
        assert r_v2.status_code == 202
        v2_job_id = UUID(r_v2.json()["data"]["job"]["id"])
        rev_after_v2 = r_v2.json()["data"]["document"]["revision"]

        r_v3 = await client.post(
            f"{base}/documents/{doc_id}/versions",
            headers=_auth(
                operator_tok,
                **{"If-Match": f'"{rev_after_v2}"', "Idempotency-Key": uuid4().hex},
            ),
            files={"file": ("manual.md", b"# Manual v3\n\nPenalty 300.\n", "text/markdown")},
            data={"display_name": "Manual v3 Live", "category": "ops", "tags": "latest,v3"},
        )
        assert r_v3.status_code == 202
        v3_id = r_v3.json()["data"]["version"]["id"]
        v3_job_id = UUID(r_v3.json()["data"]["job"]["id"])
        rev_after_v3 = r_v3.json()["data"]["document"]["revision"]

        # Claim both v2 and v3, execute v3 FIRST, then v2 SECOND
        claimed_v2 = await worker.claim_next_job(worker_id="w-v2", lease_seconds=60)
        assert claimed_v2 is not None and claimed_v2.job_id == v2_job_id
        claimed_v3 = await worker.claim_next_job(worker_id="w-v3", lease_seconds=60)
        assert claimed_v3 is not None and claimed_v3.job_id == v3_job_id

        await worker.execute_claimed_job(claimed_v3, worker_id="w-v3")
        await worker.execute_claimed_job(claimed_v2, worker_id="w-v2")

        r_doc_after = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc_after.json()["data"]["published_version_id"] == v3_id
        assert r_doc_after.json()["data"]["published_version"]["display_name"] == "Manual v3 Live"

        r_job_v2 = await client.get(f"{base}/jobs/{v2_job_id}", headers=_auth(analyst_tok))
        assert r_job_v2.json()["data"]["status"] == "cancelled"
        assert r_job_v2.json()["data"]["error_code"] == "SUPERSEDED_BEFORE_PUBLISH"

        # Upload v4 scanned PDF -> fails asynchronously, v3 remains live published snapshot!
        rev_before_v4 = r_doc_after.json()["data"]["revision"]
        r_v4 = await client.post(
            f"{base}/documents/{doc_id}/versions",
            headers=_auth(
                operator_tok,
                **{"If-Match": f'"{rev_before_v4}"', "Idempotency-Key": uuid4().hex},
            ),
            files={"file": ("manual_scan.pdf", _make_scanned_pdf(), "application/pdf")},
            data={"display_name": "Manual v4 Broken", "category": "ops"},
        )
        assert r_v4.status_code == 202
        v4_id = r_v4.json()["data"]["version"]["id"]
        v4_job_id = r_v4.json()["data"]["job"]["id"]
        assert await worker.process_next_job(worker_id="w-v4") is True

        r_doc_final = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc_final.json()["data"]["published_version_id"] == v3_id
        assert r_doc_final.json()["data"]["desired_version_id"] == v4_id
        assert r_doc_final.json()["data"]["desired_version"]["status"] == "failed"
        assert r_doc_final.json()["data"]["latest_job"]["id"] == v4_job_id
        assert r_doc_final.json()["data"]["latest_job"]["error_code"] == "SCANNED_PDF_UNSUPPORTED"
        assert rev_after_v3 < rev_before_v4


async def test_worker_crash_takeover_and_stale_epoch_fencing() -> None:
    """Expired worker-A lease allows worker-B takeover; stale worker-A commit is fenced out."""
    settings = get_settings()
    await _seed_m1_fixtures()
    async with _app_client(settings) as (client, storage, worker_factory):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_EMAIL)
        kb_id = await _create_test_kb(client, padmin_tok, "lease")

        worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        while await worker.process_next_job(worker_id="drain"):
            pass

        base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        r_up = await client.post(
            f"{base}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("lease.txt", b"Lease takeover verification text.", "text/plain")},
        )
        assert r_up.status_code == 202
        doc_id = r_up.json()["data"]["document"]["id"]
        job_id = UUID(r_up.json()["data"]["job"]["id"])

        # Worker A claims with 1s lease and stalls
        claimed_a = await worker.claim_next_job(worker_id="worker-a", lease_seconds=1)
        assert claimed_a is not None and claimed_a.job_id == job_id
        assert claimed_a.lease_epoch == 1
        assert claimed_a.attempt == 1

        await asyncio.sleep(1.3)

        # Worker B reclaims expired job with epoch=2
        claimed_b = await worker.claim_next_job(worker_id="worker-b", lease_seconds=60)
        assert claimed_b is not None and claimed_b.job_id == job_id
        assert claimed_b.lease_epoch == 2
        assert claimed_b.attempt == 2

        # Stale worker A tries executing -> lease fence stops it cleanly
        await worker.execute_claimed_job(
            claimed_a, worker_id="worker-a", lease_seconds=1, heartbeat_interval=10.0
        )
        r_doc_mid = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc_mid.json()["data"]["published_version_id"] is None

        # Worker B finishes cleanly
        await worker.execute_claimed_job(claimed_b, worker_id="worker-b", lease_seconds=60)
        r_doc_done = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc_done.json()["data"]["published_version_id"] is not None
        assert r_doc_done.json()["data"]["latest_job"]["status"] == "succeeded"
        assert r_doc_done.json()["data"]["latest_job"]["lease_epoch"] == 2


async def test_subprocess_hard_timeout_kill_and_dead_letter() -> None:
    """Hanging parser subprocess is terminated at timeout and enters dead_letter."""
    settings = get_settings()
    await _seed_m1_fixtures()
    async with _app_client(settings) as (client, storage, worker_factory):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_EMAIL)
        kb_id = await _create_test_kb(client, padmin_tok, "timeout")

        drain_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        while await drain_worker.process_next_job(worker_id="drain"):
            pass

        base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        r_up = await client.post(
            f"{base}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("hang.txt", b"Trigger slow parser timeout.", "text/plain")},
        )
        assert r_up.status_code == 202
        job_id = UUID(r_up.json()["data"]["job"]["id"])

        # Set max_attempts=1 on this test job so a single timeout reaches dead_letter promptly
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE public.document_processing_jobs "
                        "SET max_attempts = 1 WHERE id = :id"
                    ),
                    {"id": job_id},
                )
        finally:
            await migrator.dispose()

        timeout_worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
            parse_timeout_seconds=0.35,
            custom_parser=slow_hanging_parser,
        )
        t0 = time.monotonic()
        assert await timeout_worker.process_next_job(worker_id="timeout-worker") is True
        elapsed = time.monotonic() - t0
        assert elapsed < 3.5

        r_job = await client.get(f"{base}/jobs/{job_id}", headers=_auth(analyst_tok))
        assert r_job.status_code == 200
        assert r_job.json()["data"]["status"] == "dead_letter"
        assert r_job.json()["data"]["error_code"] == "PARSE_TIMEOUT"


async def test_30day_superseded_history_chunk_and_withdrawal_s3_purge_idempotent() -> None:
    """Verify 30-day history inspection, immediate withdrawal, idempotent DELETE, and S3 purge."""
    settings = get_settings()
    await _seed_m1_fixtures()
    async with _app_client(settings) as (client, storage, worker_factory):
        padmin_tok = await _login(client, PADMIN_A1_EMAIL)
        operator_tok = await _login(client, OPERATOR_A1_EMAIL)
        analyst_tok = await _login(client, ANALYST_A1_EMAIL)
        tenant_b_tok = await _login(client, ANALYST_B1_EMAIL)
        kb_id = await _create_test_kb(client, padmin_tok, "purge")

        worker = IngestionWorker(
            session_factory=worker_factory,
            storage=storage,
            malware_scanner=NoopMalwareScanner(app_env=settings.app_env),
            embedding_model=FakeProvider(dimension=1024),
        )
        purge_worker = PurgeWorker(session_factory=worker_factory, storage=storage)
        while await worker.process_next_job(worker_id="drain"):
            pass

        base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
        # Upload & publish v1
        r_v1 = await client.post(
            f"{base}/knowledge-bases/{kb_id}/documents",
            headers=_auth(operator_tok, **{"Idempotency-Key": uuid4().hex}),
            files={"file": ("policy.md", b"# Policy v1\n\nHistorical rule A.\n", "text/markdown")},
        )
        doc_id = r_v1.json()["data"]["document"]["id"]
        v1_id = r_v1.json()["data"]["version"]["id"]
        assert await worker.process_next_job(worker_id="w1") is True

        # Upload & publish v2 so v1 becomes superseded (30-day window)
        r_doc = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        rev1 = r_doc.json()["data"]["revision"]
        r_v2 = await client.post(
            f"{base}/documents/{doc_id}/versions",
            headers=_auth(
                operator_tok,
                **{"If-Match": f'"{rev1}"', "Idempotency-Key": uuid4().hex},
            ),
            files={"file": ("policy.md", b"# Policy v2\n\nActive rule B.\n", "text/markdown")},
        )
        v2_id = r_v2.json()["data"]["version"]["id"]
        assert await worker.process_next_job(worker_id="w2") is True

        # Upload v3 (leave queued so withdrawal must cancel it)
        r_doc2 = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        rev2 = r_doc2.json()["data"]["revision"]
        r_v3 = await client.post(
            f"{base}/documents/{doc_id}/versions",
            headers=_auth(
                operator_tok,
                **{"If-Match": f'"{rev2}"', "Idempotency-Key": uuid4().hex},
            ),
            files={"file": ("policy.md", b"# Policy v3\n\nQueued version.\n", "text/markdown")},
        )
        v3_job_id = r_v3.json()["data"]["job"]["id"]
        rev_before_del = r_v3.json()["data"]["document"]["revision"]

        # Lookup chunk IDs & S3 object keys via migrator
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.connect() as conn:
                c1_row = (
                    await conn.execute(
                        text(
                            "SELECT id FROM public.document_chunks WHERE version_id = :vid LIMIT 1"
                        ),
                        {"vid": UUID(v1_id)},
                    )
                ).mappings().one()
                c2_row = (
                    await conn.execute(
                        text(
                            "SELECT id FROM public.document_chunks WHERE version_id = :vid LIMIT 1"
                        ),
                        {"vid": UUID(v2_id)},
                    )
                ).mappings().one()
                s3_rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT storage_key, storage_version_id
                            FROM public.document_versions
                            WHERE document_id = :doc_id
                            """
                        ),
                        {"doc_id": UUID(doc_id)},
                    )
                ).mappings().all()
        finally:
            await migrator.dispose()

        c1_id = str(c1_row["id"])
        c2_id = str(c2_row["id"])

        # Both published (v2) and active 30-day superseded (v1) chunks are readable
        r_c1 = await client.get(
            f"{base}/documents/{doc_id}/versions/{v1_id}/chunks/{c1_id}",
            headers=_auth(analyst_tok),
        )
        assert r_c1.status_code == 200
        assert r_c1.json()["data"]["version_status"] == "superseded"

        r_c2 = await client.get(
            f"{base}/documents/{doc_id}/versions/{v2_id}/chunks/{c2_id}",
            headers=_auth(analyst_tok),
        )
        assert r_c2.status_code == 200
        assert r_c2.json()["data"]["version_status"] == "published"

        # Cross-tenant isolation check: Tenant B user cannot access Tenant A chunk or document
        r_cross = await client.get(
            f"/api/v1/tenants/{TENANT_B_ID}/projects/{PROJECT_A1_ID}/documents/{doc_id}",
            headers=_auth(tenant_b_tok),
        )
        assert r_cross.status_code in (403, 404)
        r_cross_chunk = await client.get(
            f"{base}/documents/{doc_id}/versions/{v2_id}/chunks/{c2_id}",
            headers=_auth(tenant_b_tok),
        )
        assert r_cross_chunk.status_code == 404

        # Expire v1's 30-day window -> immediate 404 on v1 chunk
        migrator = create_engine(settings.migrator_database_url)
        try:
            async with migrator.begin() as conn:
                await conn.execute(
                    text(
                        """
                        UPDATE public.document_versions
                        SET history_expires_at = now() - interval '1 minute'
                        WHERE id = :vid
                        """
                    ),
                    {"vid": UUID(v1_id)},
                )
        finally:
            await migrator.dispose()

        r_c1_expired = await client.get(
            f"{base}/documents/{doc_id}/versions/{v1_id}/chunks/{c1_id}",
            headers=_auth(analyst_tok),
        )
        assert r_c1_expired.status_code == 404

        # Withdraw document -> idempotent 204
        del_key = uuid4().hex
        r_del1 = await client.delete(
            f"{base}/documents/{doc_id}",
            headers=_auth(
                padmin_tok,
                **{"If-Match": f'"{rev_before_del}"', "Idempotency-Key": del_key},
            ),
        )
        assert r_del1.status_code == 204
        r_del2 = await client.delete(
            f"{base}/documents/{doc_id}",
            headers=_auth(
                padmin_tok,
                **{"If-Match": f'"{rev_before_del}"', "Idempotency-Key": del_key},
            ),
        )
        assert r_del2.status_code == 204

        # Immediately hidden & v3 job cancelled
        r_c2_after_del = await client.get(
            f"{base}/documents/{doc_id}/versions/{v2_id}/chunks/{c2_id}",
            headers=_auth(analyst_tok),
        )
        assert r_c2_after_del.status_code == 404
        r_v3_job_after = await client.get(f"{base}/jobs/{v3_job_id}", headers=_auth(analyst_tok))
        assert r_v3_job_after.json()["data"]["status"] == "cancelled"

        # Run PurgeWorker -> physical S3 VersionId objects permanently gone!
        while await purge_worker.process_next_purge_task(worker_id="purge-w"):
            pass

        r_doc_purged = await client.get(f"{base}/documents/{doc_id}", headers=_auth(analyst_tok))
        assert r_doc_purged.json()["data"]["status"] == "purged"

        for s3_item in s3_rows:
            with pytest.raises(ClientError):
                await storage.open_stream(
                    str(s3_item["storage_key"]),
                    str(s3_item["storage_version_id"]),
                )
