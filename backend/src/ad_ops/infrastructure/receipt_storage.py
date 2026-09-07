import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from ad_ops.domains.orders.entities import PrivateObjectAccess, StoredReceipt
from ad_ops.shared.errors import ApplicationError


class S3ReceiptStorage:
    def __init__(
        self, client: Any, bucket: str, *, max_bytes: int, access_ttl_seconds: int
    ) -> None:
        self._client = client
        self._bucket = bucket
        self._max_bytes = max_bytes
        self._access_ttl = access_ttl_seconds

    async def store(
        self,
        *,
        organization_id: UUID,
        receipt_id: UUID,
        content_type: str,
        data: bytes,
    ) -> StoredReceipt:
        detected = self._detect(data)
        if content_type.lower() != detected:
            raise ApplicationError(
                "RECEIPT_CONTENT_TYPE_MISMATCH",
                "The receipt content does not match its declared type.",
                422,
            )
        if not data or len(data) > self._max_bytes:
            raise ApplicationError("RECEIPT_SIZE_INVALID", "The receipt file size is invalid.", 413)
        key = f"receipts/{organization_id}/{receipt_id}"
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=detected,
            ACL="private",
            ServerSideEncryption="AES256",
        )
        return StoredReceipt(key, detected, len(data), hashlib.sha256(data).hexdigest())

    async def access(self, object_key: str, now: datetime) -> PrivateObjectAccess:
        url = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self._bucket, "Key": object_key},
            ExpiresIn=self._access_ttl,
        )
        return PrivateObjectAccess(url, now.astimezone(UTC) + timedelta(seconds=self._access_ttl))

    def _detect(self, data: bytes) -> str:
        if data.startswith(b"%PDF-"):
            return "application/pdf"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        raise ApplicationError(
            "RECEIPT_TYPE_UNSUPPORTED", "Only PDF, PNG, and JPEG receipts are accepted.", 422
        )
