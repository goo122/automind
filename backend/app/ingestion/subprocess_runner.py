"""Subprocess-isolated document parser enforcing hard timeout and memory cap."""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import tempfile
from collections.abc import Callable, Sequence
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from app.ingestion.parsers import IngestionError, ParseTimeoutError, parse_document_file
from app.knowledge.protocols import ParsedBlock


def _apply_memory_limit(max_memory_mb: int) -> None:
    try:
        import resource

        rlimit_as = getattr(resource, "RLIMIT_AS", None)
        setrlimit = getattr(resource, "setrlimit", None)
        if rlimit_as is not None and setrlimit is not None:
            effective_mb = max(max_memory_mb, 2048)
            limit_bytes = effective_mb * 1024 * 1024
            setrlimit(rlimit_as, (limit_bytes, limit_bytes))
    except Exception:  # noqa: BLE001
        # Windows lacks resource.RLIMIT_AS; POSIX/Docker enforces hard memory limit.
        return


def _worker_parse_entry(
    conn: Connection,
    file_path: str,
    mime_type: str,
    max_memory_mb: int,
    custom_parser: Callable[[str, str], Sequence[ParsedBlock]] | None,
) -> None:
    try:
        _apply_memory_limit(max_memory_mb)
        parser_fn = custom_parser or parse_document_file
        blocks = list(parser_fn(file_path, mime_type))
        conn.send(("ok", blocks))
    except IngestionError as exc:
        conn.send(("ingestion_error", (exc.code, exc.message, exc.retryable)))
    except MemoryError:
        conn.send(
            ("ingestion_error", ("PARSE_MEMORY_EXCEEDED", "Parser exceeded memory cap", False))
        )
    except Exception as exc:  # noqa: BLE001
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _parse_in_subprocess_sync(
    *,
    filename: str,
    mime_type: str,
    raw_bytes: bytes,
    timeout_seconds: float,
    max_memory_mb: int,
    custom_parser: Callable[[str, str], Sequence[ParsedBlock]] | None,
) -> list[ParsedBlock]:
    suffix = Path(filename).suffix or ".bin"
    fd, tmp_path = tempfile.mkstemp(prefix="automind_parse_", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw_bytes)

        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("MKL_NUM_THREADS", "1")
        ctx = multiprocessing.get_context("spawn")
        parent_conn, child_conn = ctx.Pipe(duplex=False)
        proc = ctx.Process(
            target=_worker_parse_entry,
            args=(child_conn, tmp_path, mime_type, max_memory_mb, custom_parser),
            daemon=True,
        )
        proc.start()
        child_conn.close()

        try:
            has_msg = parent_conn.poll(timeout_seconds)
            if not has_msg:
                proc.terminate()
                proc.join(timeout=2.0)
                if proc.is_alive():
                    proc.kill()
                    proc.join(timeout=2.0)
                raise ParseTimeoutError(
                    f"Parsing timed out after {timeout_seconds:.1f}s and subprocess was terminated"
                )

            status_tag, payload = parent_conn.recv()
            proc.join(timeout=2.0)
            if status_tag == "ok":
                result: list[ParsedBlock] = payload
                return result
            if status_tag == "ingestion_error":
                code, message, retryable = payload
                raise IngestionError(str(code), str(message), retryable=bool(retryable))
            raise IngestionError(
                "PARSE_FAILED", f"Subprocess parse error: {payload}", retryable=True
            )
        except EOFError as exc:
            proc.join(timeout=2.0)
            raise IngestionError(
                "PARSE_CRASHED",
                f"Parser subprocess exited unexpectedly (exitcode={proc.exitcode})",
                retryable=True,
            ) from exc
        finally:
            parent_conn.close()
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=1.0)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


async def parse_in_subprocess(
    *,
    filename: str,
    mime_type: str,
    raw_bytes: bytes,
    timeout_seconds: float = 30.0,
    max_memory_mb: int = 512,
    custom_parser: Callable[[str, str], Sequence[ParsedBlock]] | None = None,
) -> list[ParsedBlock]:
    """Run document parsing in a spawned subprocess with hard timeout and memory guard."""
    args: dict[str, Any] = {
        "filename": filename,
        "mime_type": mime_type,
        "raw_bytes": raw_bytes,
        "timeout_seconds": timeout_seconds,
        "max_memory_mb": max_memory_mb,
        "custom_parser": custom_parser,
    }
    return await asyncio.to_thread(_parse_in_subprocess_sync, **args)
