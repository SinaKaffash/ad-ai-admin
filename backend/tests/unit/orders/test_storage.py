import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from ad_ops.infrastructure.receipt_storage import LocalReceiptStorage, S3ReceiptStorage
from ad_ops.shared.errors import ApplicationError


class FakeS3:
    def __init__(self) -> None:
        self.puts: list[dict[str, object]] = []

    def put_object(self, **kwargs):
        self.puts.append(kwargs)

    def generate_presigned_url(self, operation, *, Params, ExpiresIn):
        return f"https://private.example.test/{Params['Key']}?expires={ExpiresIn}"


@pytest.mark.asyncio
async def test_receipt_is_private_validated_and_access_is_short_lived() -> None:
    client = FakeS3()
    storage = S3ReceiptStorage(client, "private", max_bytes=1024, access_ttl_seconds=120)
    stored = await storage.store(
        organization_id=uuid4(),
        receipt_id=uuid4(),
        content_type="image/png",
        data=b"\x89PNG\r\n\x1a\nsynthetic",
    )
    now = datetime(2026, 9, 7, tzinfo=UTC)
    access = await storage.access(stored.object_key, now)

    assert client.puts[0]["ServerSideEncryption"] == "AES256"
    assert client.puts[0]["ACL"] == "private"
    assert "private.example.test" in access.url
    assert int((access.expires_at - now).total_seconds()) == 120


@pytest.mark.asyncio
async def test_spoofed_or_oversized_receipt_is_rejected_before_storage() -> None:
    client = FakeS3()
    storage = S3ReceiptStorage(client, "private", max_bytes=10, access_ttl_seconds=120)
    with pytest.raises(ApplicationError) as spoofed:
        await storage.store(
            organization_id=uuid4(), receipt_id=uuid4(), content_type="image/jpeg", data=b"%PDF-x"
        )
    with pytest.raises(ApplicationError) as oversized:
        await storage.store(
            organization_id=uuid4(),
            receipt_id=uuid4(),
            content_type="application/pdf",
            data=b"%PDF-" + b"x" * 20,
        )
    assert spoofed.value.code == "RECEIPT_CONTENT_TYPE_MISMATCH"
    assert oversized.value.code == "RECEIPT_SIZE_INVALID"
    assert client.puts == []


@pytest.mark.asyncio
async def test_local_receipt_access_is_signed_and_expires() -> None:
    now = datetime.now(UTC)
    root = Path("backend/.test-artifacts") / str(uuid4())
    storage = LocalReceiptStorage(
        str(root),
        "local-receipt-signing-key-at-least-32-bytes",
        "http://127.0.0.1:8000",
        max_bytes=1024,
        access_ttl_seconds=120,
    )
    stored = await storage.store(
        organization_id=uuid4(),
        receipt_id=uuid4(),
        content_type="image/png",
        data=b"\x89PNG\r\n\x1a\ncontent",
    )
    access = await storage.access(stored.object_key, now)
    token = access.url.rsplit("/", 1)[1]

    assert storage.resolve(token, now).read_bytes() == b"\x89PNG\r\n\x1a\ncontent"
    with pytest.raises(ApplicationError):
        storage.resolve(f"{token[:-1]}0", now)
    with pytest.raises(ApplicationError):
        storage.resolve(token, now + timedelta(seconds=121))
    shutil.rmtree(root)
