"""Global pytest fixtures ensuring synthetic test KBs are cleaned up after test runs."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from app.cli.main import cleanup_synthetic_test_kbs
from app.core.config import get_settings


@pytest.fixture(scope="session", autouse=True)
def _cleanup_synthetic_kbs_after_session() -> Iterator[None]:
    """Leave Postgres free of qa-sec-*/xdim-* synthetic KBs once tests finish."""
    yield
    asyncio.run(cleanup_synthetic_test_kbs(get_settings().migrator_database_url))
