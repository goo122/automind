"""Structured PDF, DOCX, and Markdown/Text parsers with per-page scanned PDF interception."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import docx
import pymupdf
from docx.document import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.knowledge.protocols import ParsedBlock


class IngestionError(Exception):
    """Typed ingestion pipeline error mapped to job error_code."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ScannedPdfError(IngestionError):
    """Raised when a PDF contains scanned image pages lacking extractable text."""

    def __init__(
        self,
        message: str = "Scanned PDF detected without OCR text layer (SCANNED_PDF_UNSUPPORTED)",
    ) -> None:
        super().__init__("SCANNED_PDF_UNSUPPORTED", message, retryable=False)


class ParseTimeoutError(IngestionError):
    """Raised when document parsing exceeds hard subprocess timeout."""

    def __init__(self, message: str = "Document parsing exceeded hard timeout") -> None:
        super().__init__("PARSE_TIMEOUT", message, retryable=True)


class MalwareDetectedError(IngestionError):
    """Raised when malware scanner flags an uploaded object."""

    def __init__(self, message: str = "Uploaded file rejected by malware scanner") -> None:
        super().__init__("MALWARE_DETECTED", message, retryable=False)


class ChecksumMismatchError(IngestionError):
    """Raised when object bytes downloaded from S3 fail SHA-256 verification."""

    def __init__(self, message: str = "Object SHA-256 verification failed") -> None:
        super().__init__("CHECKSUM_MISMATCH", message, retryable=True)


def _rows_to_markdown_table(rows: list[list[str]]) -> str:
    cleaned = [
        [cell.replace("\n", " ").replace("|", "\\|").strip() for cell in row]
        for row in rows
    ]
    cleaned = [row for row in cleaned if any(cell for cell in row)]
    if not cleaned:
        return ""
    col_count = max(len(r) for r in cleaned)
    normalized = [r + [""] * (col_count - len(r)) for r in cleaned]
    header = normalized[0]
    separator = ["---"] * col_count
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


class PyMuPDFParser:
    """PDF parser using PyMuPDF with table extraction and scanned-page detection."""

    MIN_VISIBLE_CHARS_PER_PAGE = 20
    MIN_RASTER_AREA_RATIO = 0.65

    def parse(self, file_path: str, mime_type: str) -> list[ParsedBlock]:
        """Parse digital PDF text & tables, rejecting scanned PDFs without false positives."""
        _ = mime_type
        blocks: list[ParsedBlock] = []
        scanned_pages = 0
        total_pages = 0

        with pymupdf.open(file_path) as doc:
            if doc.needs_pass:
                raise IngestionError(
                    "ENCRYPTED_PDF_UNSUPPORTED",
                    "Password-protected PDF files are not supported",
                    retryable=False,
                )
            total_pages = len(doc)
            if total_pages == 0:
                raise IngestionError(
                    "EMPTY_DOCUMENT",
                    "PDF document contains zero pages",
                    retryable=False,
                )

            current_section = ""
            for page_idx in range(total_pages):
                page = doc[page_idx]
                page_no = page_idx + 1
                raw_text = str(page.get_text("text") or "").strip()
                visible_chars = len(re.sub(r"\s+", "", raw_text))
                raster_ratio = self._compute_raster_area_ratio(page)

                if (
                    visible_chars < self.MIN_VISIBLE_CHARS_PER_PAGE
                    and raster_ratio >= self.MIN_RASTER_AREA_RATIO
                ):
                    scanned_pages += 1
                    continue

                table_blocks, excluded_rects = self._extract_page_tables(
                    page, page_no=page_no, section_path=current_section
                )
                prose_text = self._extract_prose_excluding_tables(page, excluded_rects)
                if prose_text:
                    for line in prose_text.splitlines():
                        stripped = line.strip()
                        if stripped.startswith("#"):
                            current_section = stripped.lstrip("#").strip()
                    blocks.append(
                        ParsedBlock(
                            content=prose_text,
                            page_start=page_no,
                            page_end=page_no,
                            section_path=current_section or None,
                            is_table=False,
                        )
                    )
                blocks.extend(table_blocks)

        has_majority_scanned = scanned_pages == total_pages or (scanned_pages / total_pages) >= 0.5
        if scanned_pages > 0 and has_majority_scanned:
            raise ScannedPdfError()
        if not blocks:
            raise IngestionError(
                "EMPTY_DOCUMENT",
                "PDF document contains no extractable text or tables",
                retryable=False,
            )
        return blocks

    def _compute_raster_area_ratio(self, page: Any) -> float:
        page_rect = page.rect
        page_area = float(page_rect.get_area())
        if page_area <= 0.0:
            return 0.0
        img_area = 0.0
        for info in page.get_image_info():
            bbox = info.get("bbox")
            if not bbox:
                continue
            clipped = pymupdf.Rect(bbox) & page_rect
            if not clipped.is_empty:
                img_area += float(clipped.get_area())
        return min(1.0, img_area / page_area)

    def _extract_page_tables(
        self,
        page: Any,
        *,
        page_no: int,
        section_path: str,
    ) -> tuple[list[ParsedBlock], list[Any]]:
        table_blocks: list[ParsedBlock] = []
        excluded_rects: list[Any] = []
        # Prefer the PDF's explicit grid before falling back to inferred tables.
        finder = page.find_tables(strategy="lines")
        if not finder.tables:
            finder = page.find_tables()
        tables = getattr(finder, "tables", None)
        if tables is None:
            return table_blocks, excluded_rects

        for tab in tables:
            raw_rows = tab.extract()
            str_rows = [[str(cell or "") for cell in row] for row in raw_rows if row]
            md = _rows_to_markdown_table(str_rows)
            if md:
                table_blocks.append(
                    ParsedBlock(
                        content=md,
                        page_start=page_no,
                        page_end=page_no,
                        section_path=section_path or None,
                        is_table=True,
                    )
                )
                if getattr(tab, "bbox", None):
                    excluded_rects.append(pymupdf.Rect(tab.bbox))
        return table_blocks, excluded_rects

    def _extract_prose_excluding_tables(self, page: Any, table_rects: list[Any]) -> str:
        if not table_rects:
            return str(page.get_text("text") or "").strip()

        kept_parts: list[str] = []
        for block in page.get_text("blocks"):
            if len(block) < 7 or int(block[6]) != 0:
                continue
            block_rect = pymupdf.Rect(block[:4])
            block_area = max(float(block_rect.get_area()), 1.0)
            overlaps_table = any(
                float((block_rect & trect).get_area()) / block_area > 0.5
                for trect in table_rects
            )
            if not overlaps_table:
                txt = str(block[4]).strip()
                if txt:
                    kept_parts.append(txt)
        return "\n\n".join(kept_parts).strip()


class DocxParser:
    """DOCX parser preserving paragraph/table document order and heading section_path."""

    def parse(self, file_path: str, mime_type: str) -> list[ParsedBlock]:
        """Parse paragraphs and tables sequentially from DOCX body XML."""
        _ = mime_type
        document = docx.Document(file_path)
        blocks: list[ParsedBlock] = []
        headings: dict[int, str] = {}
        prose_buffer: list[str] = []

        def _current_section() -> str | None:
            if not headings:
                return None
            return " > ".join(headings[lvl] for lvl in sorted(headings))

        def _flush_prose() -> None:
            if prose_buffer:
                blocks.append(
                    ParsedBlock(
                        content="\n\n".join(prose_buffer),
                        page_start=None,
                        page_end=None,
                        section_path=_current_section(),
                        is_table=False,
                    )
                )
                prose_buffer.clear()

        for child in document.element.body.iterchildren():
            if isinstance(child, CT_P):
                para = Paragraph(child, document)
                text = para.text.strip()
                if not text:
                    continue
                style_name = (para.style.name if para.style else "") or ""
                if style_name.startswith("Heading"):
                    _flush_prose()
                    level_digits = "".join(ch for ch in style_name if ch.isdigit())
                    level = int(level_digits) if level_digits else 1
                    for key in [k for k in headings if k >= level]:
                        del headings[key]
                    headings[level] = text
                else:
                    prose_buffer.append(text)
            elif isinstance(child, CT_Tbl):
                _flush_prose()
                if isinstance(document, DocxDocument):
                    tbl = Table(child, document)
                    rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
                    md = _rows_to_markdown_table(rows)
                    if md:
                        blocks.append(
                            ParsedBlock(
                                content=md,
                                page_start=None,
                                page_end=None,
                                section_path=_current_section(),
                                is_table=True,
                            )
                        )

        _flush_prose()
        if not blocks:
            raise IngestionError(
                "EMPTY_DOCUMENT",
                "DOCX document contains no extractable paragraphs or tables",
                retryable=False,
            )
        return blocks


class TextMarkdownParser:
    """Parser for UTF-8 Markdown and plain text files splitting prose and pipe tables."""

    _SEPARATOR_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$")

    def parse(self, file_path: str, mime_type: str) -> list[ParsedBlock]:
        """Split UTF-8 text/Markdown into heading-scoped prose and Markdown table blocks."""
        _ = mime_type
        raw = Path(file_path).read_text(encoding="utf-8")
        lines = raw.splitlines()
        blocks: list[ParsedBlock] = []
        headings: dict[int, str] = {}
        prose_lines: list[str] = []
        idx = 0

        def _section() -> str | None:
            if not headings:
                return None
            return " > ".join(headings[lvl] for lvl in sorted(headings))

        def _flush_prose() -> None:
            content = "\n".join(prose_lines).strip()
            prose_lines.clear()
            if content:
                blocks.append(
                    ParsedBlock(
                        content=content,
                        page_start=None,
                        page_end=None,
                        section_path=_section(),
                        is_table=False,
                    )
                )

        while idx < len(lines):
            line = lines[idx]
            stripped = line.strip()

            heading_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
            if heading_match:
                _flush_prose()
                level = len(heading_match.group(1))
                for key in [k for k in headings if k >= level]:
                    del headings[key]
                headings[level] = heading_match.group(2).strip()
                prose_lines.append(stripped)
                idx += 1
                continue

            if (
                stripped.startswith("|")
                and idx + 1 < len(lines)
                and self._SEPARATOR_RE.match(lines[idx + 1].strip())
            ):
                _flush_prose()
                table_lines = [stripped, lines[idx + 1].strip()]
                idx += 2
                while idx < len(lines) and lines[idx].strip().startswith("|"):
                    table_lines.append(lines[idx].strip())
                    idx += 1
                blocks.append(
                    ParsedBlock(
                        content="\n".join(table_lines),
                        page_start=None,
                        page_end=None,
                        section_path=_section(),
                        is_table=True,
                    )
                )
                continue

            prose_lines.append(line)
            idx += 1

        _flush_prose()
        if not blocks:
            raise IngestionError(
                "EMPTY_DOCUMENT",
                "Text/Markdown document contains no non-blank content",
                retryable=False,
            )
        return blocks


def parse_document_file(file_path: str, mime_type: str) -> Sequence[ParsedBlock]:
    """Dispatch document parsing based on canonical MIME type."""
    if mime_type == "application/pdf":
        return PyMuPDFParser().parse(file_path, mime_type)
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return DocxParser().parse(file_path, mime_type)
    if mime_type in ("text/markdown", "text/plain"):
        return TextMarkdownParser().parse(file_path, mime_type)
    raise IngestionError(
        "UNSUPPORTED_FILE_TYPE",
        f"Unsupported MIME type for parser: {mime_type}",
        retryable=False,
    )
