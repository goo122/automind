"""Canonical API response envelopes and pagination contracts."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ApiResult[T](BaseModel):
    """Standard success envelope wrapping all 200/201/202 JSON payloads."""

    data: T
    request_id: str


class ErrorDetail(BaseModel):
    """Structured machine-readable error payload."""

    code: str
    message: str
    details: dict[str, Any] | None = None


class ApiError(BaseModel):
    """Standard error envelope."""

    error: ErrorDetail
    request_id: str


class Page[T](BaseModel):
    """Cursor-based pagination container."""

    items: list[T]
    next_cursor: str | None = None
