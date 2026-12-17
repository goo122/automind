"""Async worker entrypoint executing document ingestion, S3/DB purges, and cleanups."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket

from sqlalchemy import text

from app.agent.goals import goal_loop
from app.analytics.reports import report_loop
from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.storage import S3ObjectStorage
from app.ingestion.ocr import create_ocr_provider
from app.ingestion.processor import IngestionWorker
from app.ingestion.purge import PurgeWorker
from app.ingestion.rebuild import RebuildWorker
from app.knowledge.scanner import create_malware_scanner
from app.model_gateway.adapters import register_adapters
from app.model_gateway.fake_provider import FakeProvider
from app.model_gateway.gateway import ModelGatewayService

logger = get_logger(__name__)


async def run_worker_loop(stop_event: asyncio.Event | None = None) -> None:
    """Run ingestion and purge polling loop until shutdown signal is received."""
    settings = get_settings()
    configure_logging(settings.log_level)
    register_adapters()
    resolved_stop = stop_event or asyncio.Event()
    worker_id = f"{socket.gethostname()}:{os.getpid()}"

    engine = create_engine(settings.worker_database_url)
    api_engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )
    scanner = create_malware_scanner(settings, storage)
    gateway = ModelGatewayService(session_factory=session_factory, settings=settings)
    ocr_provider = create_ocr_provider(settings, gateway=gateway)
    embedder = FakeProvider(dimension=1024, mode="normal", model_revision="fake-model-v1")

    ingestion_worker = IngestionWorker(
        session_factory=session_factory,
        storage=storage,
        malware_scanner=scanner,
        embedding_model=embedder,
        gateway=gateway,
        ocr_provider=ocr_provider,
        ocr_min_confidence=settings.ocr_min_confidence,
    )
    purge_worker = PurgeWorker(
        session_factory=session_factory,
        storage=storage,
    )
    rebuild_worker = RebuildWorker(
        session_factory=session_factory,
        storage=storage,
        gateway=gateway,
        ocr_provider=ocr_provider,
    )

    logger.info(
        "worker_started",
        worker_id=worker_id,
        app_env=settings.app_env,
        model_provider=settings.model_provider,
        ocr_enabled=settings.ocr_enabled,
        ocr_provider=settings.ocr_provider,
        ocr_active=ocr_provider is not None,
    )
    idle_cycles = 0
    report_scheduler = asyncio.create_task(report_loop(api_engine, engine))
    goal_scheduler = asyncio.create_task(goal_loop(api_engine, engine))
    try:
        while not resolved_stop.is_set():
            did_ingest = await ingestion_worker.process_next_job(
                worker_id=worker_id,
                lease_seconds=60,
                heartbeat_interval=30.0,
            )
            did_purge = await purge_worker.process_next_purge_task(
                worker_id=worker_id,
                lease_seconds=60,
            )
            did_rebuild = await rebuild_worker.process_next_rebuild(worker_id=worker_id)
            if did_ingest or did_purge or did_rebuild:
                idle_cycles = 0
                continue

            idle_cycles += 1
            if idle_cycles % 30 == 0:
                async with session_factory() as session, session.begin():
                    await session.execute(text("SELECT * FROM public.app_execute_purge_batch(50)"))
                logger.info("worker_heartbeat", status="idle", worker_id=worker_id)

            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(resolved_stop.wait(), timeout=1.0)
    finally:
        report_scheduler.cancel()
        goal_scheduler.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await goal_scheduler
        with contextlib.suppress(asyncio.CancelledError):
            await report_scheduler
        await api_engine.dispose()
        await engine.dispose()
        logger.info("worker_stopped", worker_id=worker_id)


def main() -> None:
    """CLI entrypoint for worker service."""
    loop = asyncio.new_event_loop()
    stop_event = asyncio.Event()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        loop.run_until_complete(run_worker_loop(stop_event))
    finally:
        loop.close()


if __name__ == "__main__":
    main()
