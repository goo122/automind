"""Upload size, magic-byte, ZIP-bomb, encoding, and metadata validation helpers."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from fastapi import UploadFile

from app.core.errors import AppError

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MiB
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MiB ZIP-bomb ceiling
MAX_DOCX_COMPRESSION_RATIO = 100
MAX_DOCX_ENTRIES = 2000

_EXTENSION_TO_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".txt": "text/plain",
}


@dataclass(frozen=True)
class ValidatedUpload:
    """Normalized upload payload ready for S3 persistence."""

    safe_filename: str
    extension: str
    canonical_mime: str
    raw_bytes: bytes
    size_bytes: int
    checksum_sha256: str


async def read_upload_with_limit(
    upload: UploadFile,
    *,
    max_bytes: int = MAX_UPLOAD_BYTES,
    chunk_size: int = 256 * 1024,
) -> bytes:
    """Stream upload in chunks and abort immediately if it exceeds 20 MiB."""
    buf = bytearray()
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise AppError(
                status_code=413,
                code="FILE_TOO_LARGE",
                message=f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MiB",
            )
        buf.extend(chunk)
    if not buf:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Uploaded file must not be empty",
        )
    return bytes(buf)


def validate_upload_payload(raw_filename: str | None, raw_bytes: bytes) -> ValidatedUpload:
    """Sanitize filename and verify extension, magic bytes, ZIP-bomb bounds, and encoding."""
    if not raw_bytes:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Uploaded file must not be empty",
        )
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise AppError(
            status_code=413,
            code="FILE_TOO_LARGE",
            message="File exceeds maximum allowed size of 20 MiB",
        )

    candidate = Path((raw_filename or "").strip()).name
    if not candidate:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Filename is required",
        )
    ext = Path(candidate).suffix.lower()
    canonical_mime = _EXTENSION_TO_MIME.get(ext)
    if canonical_mime is None:
        raise AppError(
            status_code=415,
            code="UNSUPPORTED_FILE_TYPE",
            message="Only .pdf, .docx, .md, and .txt files are supported",
        )

    safe_stem = Path(candidate).stem.strip() or "document"
    safe_filename = f"{safe_stem}{ext}"[:255]

    if ext == ".pdf":
        _validate_pdf_magic(raw_bytes)
    elif ext == ".docx":
        _validate_docx_archive(raw_bytes)
    else:
        _validate_utf8_text(raw_bytes)

    return ValidatedUpload(
        safe_filename=safe_filename,
        extension=ext,
        canonical_mime=canonical_mime,
        raw_bytes=raw_bytes,
        size_bytes=len(raw_bytes),
        checksum_sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def _validate_pdf_magic(raw_bytes: bytes) -> None:
    if not raw_bytes.lstrip()[:8].startswith(b"%PDF-"):
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="File does not contain a valid PDF header",
        )


def _validate_docx_archive(raw_bytes: bytes) -> None:
    if not raw_bytes.startswith(b"PK\x03\x04"):
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="File does not contain a valid DOCX ZIP signature",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise AppError(
                    status_code=422,
                    code="INVALID_FILE_CONTENT",
                    message="DOCX archive exceeds maximum allowed entry count",
                )
            total_uncompressed = 0
            names = set()
            for info in infos:
                names.add(info.filename)
                if info.file_size < 0:
                    raise AppError(
                        status_code=422,
                        code="INVALID_FILE_CONTENT",
                        message="Corrupt DOCX archive metadata",
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise AppError(
                        status_code=422,
                        code="INVALID_FILE_CONTENT",
                        message="DOCX uncompressed size exceeds safety limit",
                    )
                if (
                    info.compress_size > 0
                    and info.file_size > 1024 * 1024
                    and (info.file_size / info.compress_size) > MAX_DOCX_COMPRESSION_RATIO
                ):
                    raise AppError(
                        status_code=422,
                        code="INVALID_FILE_CONTENT",
                        message="DOCX archive compression ratio exceeds safety limit",
                    )
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise AppError(
                    status_code=422,
                    code="INVALID_FILE_CONTENT",
                    message="ZIP archive is missing required DOCX XML parts",
                )
    except AppError:
        raise
    except zipfile.BadZipFile as exc:
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="Uploaded DOCX archive is corrupted",
        ) from exc


def _validate_utf8_text(raw_bytes: bytes) -> None:
    if b"\x00" in raw_bytes:
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="Text/Markdown document must not contain binary NUL bytes",
        )
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="Text/Markdown document must be valid UTF-8",
        ) from exc
    if not text.strip():
        raise AppError(
            status_code=422,
            code="INVALID_FILE_CONTENT",
            message="Text/Markdown document must not be blank",
        )


def normalize_tags(raw_tags: list[str] | str | None) -> list[str]:
    """Normalize tags from repeated form fields, JSON list, or comma-separated text."""
    tokens: list[str] = []
    if raw_tags is None:
        return []
    if isinstance(raw_tags, str):
        stripped = raw_tags.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="tags JSON must be a valid array of strings",
                ) from exc
            if not isinstance(parsed, list):
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="tags JSON must be an array",
                )
            items = [str(item) for item in parsed]
        else:
            items = stripped.split(",")
    else:
        for entry in raw_tags:
            if entry.strip().startswith("["):
                tokens.extend(normalize_tags(entry))
            else:
                tokens.extend(entry.split(","))
        items = tokens
        tokens = []

    seen: set[str] = set()
    normalized: list[str] = []
    for item in items:
        clean = item.strip()
        if not clean:
            continue
        if len(clean) > 48:
            raise AppError(
                status_code=422,
                code="INVALID_INPUT",
                message="Each tag must be at most 48 characters",
            )
        if clean not in seen:
            seen.add(clean)
            normalized.append(clean)
    if len(normalized) > 20:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="At most 20 tags are allowed per document version",
        )
    return normalized


def validate_effective_range(
    effective_from: datetime | None,
    effective_to: datetime | None,
) -> None:
    """Enforce effective_from <= effective_to when both bounds are provided."""
    if effective_from is not None and effective_to is not None and effective_from > effective_to:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="effective_from must be earlier than or equal to effective_to",
        )
