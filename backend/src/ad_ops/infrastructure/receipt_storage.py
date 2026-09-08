import asyncio
import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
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


class LocalReceiptStorage(S3ReceiptStorage):
    """Private development storage with expiring, tamper-evident access tokens."""

    def __init__(
        self,
        root: str,
        signing_key: str,
        public_api_base_url: str,
        *,
        max_bytes: int,
        access_ttl_seconds: int,
    ) -> None:
        super().__init__(None, "local", max_bytes=max_bytes, access_ttl_seconds=access_ttl_seconds)
        self._root = Path(root).resolve()
        self._signing_key = signing_key.encode()
        self._public_api_base_url = public_api_base_url.rstrip("/")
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
        path = self._safe_path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(write)
        return StoredReceipt(key, detected, len(data), hashlib.sha256(data).hexdigest())

    async def access(self, object_key: str, now: datetime) -> PrivateObjectAccess:
        expires_at = now.astimezone(UTC) + timedelta(seconds=self._access_ttl)
        payload = json.dumps(
            {"key": object_key, "expires": int(expires_at.timestamp())},
            separators=(",", ":"),
        ).encode()
        encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
        signature = hmac.new(self._signing_key, encoded.encode(), hashlib.sha256).hexdigest()
        return PrivateObjectAccess(
            f"{self._public_api_base_url}/v1/receipt-objects/{encoded}.{signature}",
            expires_at,
        )

    def resolve(self, token: str, now: datetime) -> Path:
        try:
            encoded, signature = token.rsplit(".", 1)
            expected = hmac.new(self._signing_key, encoded.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError
            padding = "=" * (-len(encoded) % 4)
            payload = json.loads(base64.urlsafe_b64decode(encoded + padding))
            if int(payload["expires"]) < int(now.astimezone(UTC).timestamp()):
                raise ValueError
            path = self._safe_path(str(payload["key"]))
            if not path.is_file():
                raise ValueError
            return path
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ApplicationError(
                "RECEIPT_ACCESS_INVALID", "The receipt access link is invalid or expired.", 404
            ) from exc

    def _safe_path(self, object_key: str) -> Path:
        path = (self._root / object_key).resolve()
        if not path.is_relative_to(self._root) or not object_key.startswith("receipts/"):
            raise ValueError("unsafe receipt object key")
        return path
