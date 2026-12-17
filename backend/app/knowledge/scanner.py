"""ClamAV clamd INSTREAM malware scanner and runtime scanner factory."""

from __future__ import annotations

import asyncio
import struct
from typing import Literal

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.storage import ObjectStorage
from app.knowledge.protocols import MalwareScanner, NoopMalwareScanner

logger = get_logger(__name__)

_SCAN_CHUNK_BYTES = 64 * 1024


class ClamAVMalwareScanner:
    """Stream S3 object versions over TCP to clamd using zINSTREAM\\0 without disk staging."""

    def __init__(
        self,
        *,
        storage: ObjectStorage,
        host: str = "clamav",
        port: int = 3310,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._storage = storage
        self._host = host
        self._port = port
        self._timeout_seconds = timeout_seconds

    async def scan_object(
        self,
        key: str,
        version_id: str,
    ) -> Literal["clean", "infected", "unavailable"]:
        """Scan stored object stream with clamd fail-closed semantics."""
        try:
            return await asyncio.wait_for(
                self._scan_via_instream(key=key, version_id=version_id),
                timeout=self._timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "clamav_scan_unavailable",
                host=self._host,
                port=self._port,
                error_type=type(exc).__name__,
            )
            return "unavailable"

    async def _scan_via_instream(
        self,
        *,
        key: str,
        version_id: str,
    ) -> Literal["clean", "infected", "unavailable"]:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\x00")
            await writer.drain()

            stream = await self._storage.open_stream(key, version_id)
            try:
                while True:
                    chunk = await asyncio.to_thread(stream.read, _SCAN_CHUNK_BYTES)
                    if not chunk:
                        break
                    writer.write(struct.pack("!I", len(chunk)))
                    writer.write(chunk)
                    await writer.drain()
            finally:
                await asyncio.to_thread(stream.close)

            writer.write(b"\x00\x00\x00\x00")
            await writer.drain()

            raw_reply = await reader.read(4096)
            reply = raw_reply.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
            if reply.endswith("OK"):
                return "clean"
            if "FOUND" in reply:
                logger.warning("clamav_malware_detected", signature=reply[:128])
                return "infected"
            logger.warning("clamav_unexpected_reply", reply=reply[:128])
            return "unavailable"
        finally:
            writer.close()
            await writer.wait_closed()


def create_malware_scanner(settings: Settings, storage: ObjectStorage) -> MalwareScanner:
    """Instantiate configured malware scanner obeying production security guards."""
    if settings.malware_scanner == "clamav":
        return ClamAVMalwareScanner(
            storage=storage,
            host=settings.clamav_host,
            port=settings.clamav_port,
            timeout_seconds=settings.clamav_timeout_seconds,
        )
    return NoopMalwareScanner(app_env=settings.app_env)
