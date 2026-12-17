"""Document parsing and malware scanning protocols for ingestion."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class ParsedBlock:
    """Structured extracted text or Markdown table block from a document."""

    content: str
    page_start: int | None
    page_end: int | None
    section_path: str | None
    is_table: bool


class DocumentParser(Protocol):
    """Pluggable parser interface (extensible for Phase 2 OCR)."""

    def parse(self, file_path: str, mime_type: str) -> Sequence[ParsedBlock]: ...


class MalwareScanner(Protocol):
    """Pluggable object malware scanner executed before publishing."""

    async def scan_object(
        self,
        key: str,
        version_id: str,
    ) -> Literal["clean", "infected", "unavailable"]: ...


class NoopMalwareScanner:
    """Development-only scanner placeholder; strictly forbidden in production."""

    def __init__(self, *, app_env: str) -> None:
        if app_env == "production":
            raise RuntimeError("NoopMalwareScanner cannot be instantiated in production")
        logger.warning("malware_scanner_noop_active", app_env=app_env)

    async def scan_object(
        self,
        key: str,
        version_id: str,
    ) -> Literal["clean", "infected", "unavailable"]:
        _ = (key, version_id)
        return "clean"
