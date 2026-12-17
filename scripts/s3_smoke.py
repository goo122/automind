"""S3 Object Versioning smoke test for M0 acceptance."""

from __future__ import annotations

import asyncio
import hashlib
import io
import sys
import uuid
from pathlib import Path

from botocore.exceptions import ClientError

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.core.storage import S3ObjectStorage


async def run_smoke() -> None:
    settings = get_settings()
    storage = S3ObjectStorage(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket,
        region=settings.s3_region,
    )

    print(
        f"[S3 Smoke] Ensuring versioned bucket: "
        f"{settings.s3_bucket} @ {settings.s3_endpoint_url}"
    )
    await storage.ensure_versioned_bucket()

    key = f"smoke/{uuid.uuid4()}/manual.txt"
    v1_bytes = b"AutoMind v1 delivery checklist"
    v2_bytes = b"AutoMind v2 delivery checklist updated"

    v1_obj = await storage.put_object(key, io.BytesIO(v1_bytes), len(v1_bytes), "text/plain")
    v2_obj = await storage.put_object(key, io.BytesIO(v2_bytes), len(v2_bytes), "text/plain")

    assert v1_obj.storage_version_id and v2_obj.storage_version_id, "VersionId must not be empty"
    assert v1_obj.storage_version_id != v2_obj.storage_version_id, (
        "Distinct writes must produce distinct VersionIds"
    )
    assert v1_obj.checksum_sha256 == hashlib.sha256(v1_bytes).hexdigest()

    # Exact read of v1 while v2 is latest
    stream = await storage.open_stream(key, v1_obj.storage_version_id)
    read_v1 = stream.read()
    assert read_v1 == v1_bytes, "Reading v1 by VersionId must return exact v1 content"

    # Physical delete of v1 by explicit VersionId
    await storage.delete_object_version(key, v1_obj.storage_version_id)
    deleted_verified = False
    try:
        await storage.open_stream(key, v1_obj.storage_version_id)
    except ClientError:
        deleted_verified = True
    assert deleted_verified, "Deleted VersionId must not remain readable"

    # Verify v2 remains intact, then clean up v2
    stream_v2 = await storage.open_stream(key, v2_obj.storage_version_id)
    assert stream_v2.read() == v2_bytes
    await storage.delete_object_version(key, v2_obj.storage_version_id)

    print(
        "[S3 Smoke] PASS: PutBucketVersioning, distinct VersionIds, exact version read, "
        "and permanent VersionId purge verified."
    )


if __name__ == "__main__":
    asyncio.run(run_smoke())
