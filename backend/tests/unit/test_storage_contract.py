"""Tests for versioned S3ObjectStorage contract using an in-memory S3 mock."""

from __future__ import annotations

import hashlib
import io
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.core.storage import S3ObjectStorage


class _MockBody:
    def __init__(self, content: bytes) -> None:
        self._content = content

    def read(self) -> bytes:
        return self._content


class _FakeS3Client:
    def __init__(self, *, return_version_id: bool = True) -> None:
        self.return_version_id = return_version_id
        self.buckets: dict[str, str] = {}
        self.objects: dict[tuple[str, str, str], bytes] = {}
        self._seq = 0

    def head_bucket(self, *, Bucket: str) -> None:
        if Bucket not in self.buckets:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadBucket")

    def create_bucket(self, *, Bucket: str) -> None:
        self.buckets[Bucket] = "Disabled"

    def put_bucket_versioning(
        self,
        *,
        Bucket: str,
        VersioningConfiguration: dict[str, str],
    ) -> None:
        self.buckets[Bucket] = VersioningConfiguration["Status"]

    def get_bucket_versioning(self, *, Bucket: str) -> dict[str, str]:
        return {"Status": self.buckets.get(Bucket, "Disabled")}

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
    ) -> dict[str, Any]:
        _ = ContentType
        self._seq += 1
        version_id = f"ver-{self._seq}" if self.return_version_id else "null"
        self.objects[(Bucket, Key, version_id)] = Body
        return {"VersionId": version_id}

    def get_object(self, *, Bucket: str, Key: str, VersionId: str) -> dict[str, Any]:
        data = self.objects.get((Bucket, Key, VersionId))
        if data is None:
            raise KeyError("NoSuchVersion")
        return {"Body": _MockBody(data)}

    def delete_object(self, *, Bucket: str, Key: str, VersionId: str) -> None:
        self.objects.pop((Bucket, Key, VersionId), None)


async def test_s3_object_storage_versioned_lifecycle() -> None:
    fake_client = _FakeS3Client(return_version_id=True)
    storage = S3ObjectStorage(
        endpoint_url="http://localhost:9000",
        access_key="k",
        secret_key="s",
        bucket="automind-test",
        client=fake_client,
    )

    await storage.ensure_versioned_bucket()
    ok, _ = await storage.check_ready()
    assert ok is True

    v1 = b"manual version 1"
    v2 = b"manual version 2"
    obj1 = await storage.put_object("t/p/doc", io.BytesIO(v1), len(v1), "text/plain")
    obj2 = await storage.put_object("t/p/doc", io.BytesIO(v2), len(v2), "text/plain")

    assert obj1.storage_version_id != obj2.storage_version_id
    assert obj1.checksum_sha256 == hashlib.sha256(v1).hexdigest()

    stream1 = await storage.open_stream("t/p/doc", obj1.storage_version_id)
    assert stream1.read() == v1

    await storage.delete_object_version("t/p/doc", obj1.storage_version_id)
    with pytest.raises(KeyError):
        await storage.open_stream("t/p/doc", obj1.storage_version_id)

    stream2 = await storage.open_stream("t/p/doc", obj2.storage_version_id)
    assert stream2.read() == v2


async def test_s3_object_storage_rejects_unversioned_write() -> None:
    storage = S3ObjectStorage(
        endpoint_url="http://localhost:9000",
        access_key="k",
        secret_key="s",
        bucket="automind-test",
        client=_FakeS3Client(return_version_id=False),
    )
    payload = b"hello"
    with pytest.raises(RuntimeError, match="VersionId"):
        await storage.put_object("k", io.BytesIO(payload), len(payload), "text/plain")
