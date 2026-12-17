"""Versioned S3-compatible ObjectStorage contract and implementation."""

from __future__ import annotations

import asyncio
import hashlib
import io
from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


@dataclass(frozen=True)
class StoredObject:
    """Immutable metadata returned after persisting an object version."""

    storage_key: str
    storage_version_id: str
    checksum_sha256: str
    size_bytes: int


class ObjectStorage(Protocol):
    """Frozen S3-compatible versioned object storage contract."""

    async def put_object(
        self,
        key: str,
        data: BinaryIO,
        size_bytes: int,
        content_type: str,
    ) -> StoredObject: ...

    async def open_stream(self, key: str, version_id: str) -> BinaryIO: ...

    async def delete_object_version(self, key: str, version_id: str) -> None: ...


class S3ObjectStorage:
    """S3-compatible ObjectStorage requiring explicit Bucket Versioning."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
        client: Any | None = None,
    ) -> None:
        self._bucket = bucket
        self._client = client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
        )

    async def ensure_versioned_bucket(self) -> None:
        """Create private bucket if missing and enable S3 Object Versioning."""
        await asyncio.to_thread(self._ensure_versioned_bucket_sync)

    def _ensure_versioned_bucket_sync(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self._bucket)
        self._client.put_bucket_versioning(
            Bucket=self._bucket,
            VersioningConfiguration={"Status": "Enabled"},
        )

    async def put_object(
        self,
        key: str,
        data: BinaryIO,
        size_bytes: int,
        content_type: str,
    ) -> StoredObject:
        """Upload object bytes, compute SHA-256, and enforce non-empty VersionId."""
        return await asyncio.to_thread(self._put_object_sync, key, data, size_bytes, content_type)

    def _put_object_sync(
        self,
        key: str,
        data: BinaryIO,
        size_bytes: int,
        content_type: str,
    ) -> StoredObject:
        raw = data.read()
        actual_size = len(raw)
        if actual_size != size_bytes:
            raise ValueError(f"Expected {size_bytes} bytes, received {actual_size}")
        checksum = hashlib.sha256(raw).hexdigest()
        response = self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=raw,
            ContentType=content_type,
        )
        version_id = response.get("VersionId")
        if not version_id or version_id == "null":
            raise RuntimeError(
                f"S3 backend did not return a valid VersionId for bucket '{self._bucket}'. "
                "Ensure Bucket Versioning is enabled."
            )
        return StoredObject(
            storage_key=key,
            storage_version_id=str(version_id),
            checksum_sha256=checksum,
            size_bytes=actual_size,
        )

    async def open_stream(self, key: str, version_id: str) -> BinaryIO:
        """Fetch an exact object version by (key, version_id)."""
        if not version_id:
            raise ValueError("version_id is required when reading a versioned object")
        return await asyncio.to_thread(self._open_stream_sync, key, version_id)

    def _open_stream_sync(self, key: str, version_id: str) -> BinaryIO:
        response = self._client.get_object(Bucket=self._bucket, Key=key, VersionId=version_id)
        body = response["Body"].read()
        return io.BytesIO(body)

    async def delete_object_version(self, key: str, version_id: str) -> None:
        """Permanently purge a specific object version without leaving delete markers."""
        if not version_id:
            raise ValueError("version_id is required for permanent deletion")
        await asyncio.to_thread(self._delete_object_version_sync, key, version_id)

    def _delete_object_version_sync(self, key: str, version_id: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key, VersionId=version_id)

    async def check_ready(self) -> tuple[bool, str]:
        """Verify S3 bucket accessibility and versioning status."""
        return await asyncio.to_thread(self._check_ready_sync)

    def _check_ready_sync(self) -> tuple[bool, str]:
        try:
            self._client.head_bucket(Bucket=self._bucket)
            ver = self._client.get_bucket_versioning(Bucket=self._bucket)
            status = ver.get("Status", "Disabled")
            if status != "Enabled":
                return False, f"bucket versioning status={status}"
            return True, f"bucket={self._bucket},versioning=Enabled"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
