import asyncio
import hashlib
import json
import logging
import math
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ad_ops.domains.conversations.entities import (
    ConnectionChanged,
    EventKind,
    MessageChanged,
    MessagesDeleted,
    NormalizedUpdate,
)
from ad_ops.shared.errors import ApplicationError

logger = logging.getLogger(__name__)
Sleeper = Callable[[float], Awaitable[None]]


class _Rights(BaseModel):
    model_config = ConfigDict(extra="ignore")
    can_reply: bool = False


class _BusinessConnection(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1, max_length=256)
    user: dict[str, Any]
    user_chat_id: int
    date: int = Field(ge=0)
    rights: _Rights | None = None
    can_reply: bool | None = None
    is_enabled: bool


class _Chat(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    type: str = Field(min_length=1, max_length=32)


class _BusinessMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message_id: int = Field(gt=0)
    business_connection_id: str = Field(min_length=1, max_length=256)
    date: int = Field(ge=0)
    chat: _Chat
    text: str | None = Field(default=None, max_length=4096)
    caption: str | None = Field(default=None, max_length=1024)
    photo: list[dict[str, Any]] | None = None
    video: dict[str, Any] | None = None
    animation: dict[str, Any] | None = None
    document: dict[str, Any] | None = None
    audio: dict[str, Any] | None = None
    voice: dict[str, Any] | None = None
    media_group_id: str | None = Field(default=None, max_length=256)
    sender: dict[str, Any] | None = Field(default=None, alias="from")
    sender_business_bot: dict[str, Any] | None = None


class _DeletedMessages(BaseModel):
    model_config = ConfigDict(extra="ignore")
    business_connection_id: str = Field(min_length=1, max_length=256)
    chat: _Chat
    message_ids: list[int] = Field(min_length=1, max_length=1000)


class _Update(BaseModel):
    model_config = ConfigDict(extra="ignore")
    update_id: int = Field(ge=0)
    business_connection: _BusinessConnection | None = None
    business_message: _BusinessMessage | None = None
    edited_business_message: _BusinessMessage | None = None
    deleted_business_messages: _DeletedMessages | None = None

    @model_validator(mode="after")
    def one_supported_event(self) -> "_Update":
        values = (
            self.business_connection,
            self.business_message,
            self.edited_business_message,
            self.deleted_business_messages,
        )
        if sum(value is not None for value in values) != 1:
            raise ValueError("exactly one supported business update is required")
        return self


class TelegramBusinessAdapter:
    def __init__(
        self,
        *,
        api_base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 10.0,
        trust_env: bool = False,
        proxy_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        sleeper: Sleeper | None = None,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._trust_env = trust_env
        self._proxy_url = proxy_url
        self._client = client
        self._sleep = sleeper or asyncio.sleep

    def normalize(self, payload: bytes) -> NormalizedUpdate:
        try:
            parsed = _Update.model_validate_json(payload)
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            raise ApplicationError(
                "TELEGRAM_WEBHOOK_INVALID", "The webhook payload is invalid.", 400
            ) from exc

        if parsed.business_connection is not None:
            connection = parsed.business_connection
            user_id = connection.user.get("id")
            if not isinstance(user_id, int):
                raise ApplicationError(
                    "TELEGRAM_WEBHOOK_INVALID", "The webhook payload is invalid.", 400
                )
            can_reply = (
                connection.rights.can_reply
                if connection.rights is not None
                else bool(connection.can_reply)
            )
            return NormalizedUpdate(
                parsed.update_id,
                EventKind.CONNECTION_UPDATED,
                ConnectionChanged(
                    connection.id,
                    user_id,
                    connection.user_chat_id,
                    datetime.fromtimestamp(connection.date, UTC),
                    can_reply,
                    connection.is_enabled,
                ),
            )

        message = parsed.business_message or parsed.edited_business_message
        if message is not None:
            text = message.text if message.text is not None else message.caption
            content_type = _content_type(message)
            edited = parsed.edited_business_message is not None
            sender_name = None
            if message.sender is not None:
                parts = [
                    value
                    for key in ("first_name", "last_name")
                    if isinstance((value := message.sender.get(key)), str) and value.strip()
                ]
                sender_name = " ".join(parts)[:160] or None
            return NormalizedUpdate(
                parsed.update_id,
                EventKind.MESSAGE_EDITED if edited else EventKind.MESSAGE_NEW,
                MessageChanged(
                    message.business_connection_id,
                    message.chat.id,
                    message.chat.type,
                    message.message_id,
                    datetime.fromtimestamp(message.date, UTC),
                    text,
                    content_type,
                    edited,
                    message.sender.get("id") if message.sender is not None else None,
                    message.sender_business_bot is not None,
                    sender_name,
                    _media_file_id(message),
                ),
            )

        deleted = parsed.deleted_business_messages
        assert deleted is not None
        if any(message_id <= 0 for message_id in deleted.message_ids):
            raise ApplicationError(
                "TELEGRAM_WEBHOOK_INVALID", "The webhook payload is invalid.", 400
            )
        return NormalizedUpdate(
            parsed.update_id,
            EventKind.MESSAGES_DELETED,
            MessagesDeleted(
                deleted.business_connection_id,
                deleted.chat.id,
                deleted.chat.type,
                tuple(dict.fromkeys(deleted.message_ids)),
            ),
        )

    async def send_text(
        self,
        *,
        token: str,
        business_connection_id: str,
        chat_id: int,
        text: str,
    ) -> int:
        body = {
            "business_connection_id": business_connection_id,
            "chat_id": chat_id,
            "text": text,
        }
        url = f"{self._api_base_url}/bot{token}/sendMessage"
        try:
            if self._client is not None:
                response = await self._client.post(url, json=body, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(
                    trust_env=self._trust_env, proxy=self._proxy_url
                ) as client:
                    response = await client.post(url, json=body, timeout=self._timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # No HTTP request was established, so a retry cannot duplicate a
            # customer message. The response engine schedules the retry.
            logger.warning(
                "Telegram send could not establish a connection",
                extra={
                    "fields": {
                        "error_code": "TELEGRAM_API_UNAVAILABLE",
                        "error_type": type(exc).__name__,
                        "explicit_proxy_configured": self._proxy_url is not None,
                        "trust_env": self._trust_env,
                    }
                },
            )
            raise ApplicationError(
                "TELEGRAM_API_UNAVAILABLE",
                "Telegram is temporarily unavailable; the reply will be retried.",
                503,
            ) from exc
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            # The request may have reached Telegram even though no definitive
            # result reached us. Never retry automatically in this case.
            logger.warning(
                "Telegram send outcome is ambiguous",
                extra={
                    "fields": {
                        "error_code": "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                        "error_type": type(exc).__name__,
                    }
                },
            )
            raise ApplicationError(
                "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                "The reply outcome is unknown and requires human review.",
                503,
            ) from exc
        if response.status_code >= 500:
            raise ApplicationError(
                "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                "The reply outcome is unknown and requires human review.",
                503,
            )
        if response.status_code == 429:
            raise ApplicationError(
                "TELEGRAM_API_RATE_LIMITED",
                "Telegram temporarily rate-limited the reply; it will be retried.",
                503,
            )
        if response.status_code >= 400:
            raise ApplicationError("TELEGRAM_API_REJECTED", "Telegram rejected the reply.", 502)
        try:
            data = response.json()
        except ValueError as exc:
            # A successful status without a readable Telegram result cannot
            # prove whether the message was accepted.
            raise ApplicationError(
                "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                "The reply outcome is unknown and requires human review.",
                503,
            ) from exc
        if data.get("ok") is not True:
            raise ApplicationError("TELEGRAM_API_REJECTED", "Telegram rejected the reply.", 502)
        message_id = data.get("result", {}).get("message_id")
        if not isinstance(message_id, int):
            raise ApplicationError(
                "TELEGRAM_API_INVALID_RESPONSE", "Telegram returned an invalid response.", 502
            )
        return message_id

    async def send_text_streamed(
        self,
        *,
        token: str,
        business_connection_id: str,
        chat_id: int,
        text: str,
        draft_id: int,
        chunk_chars: int = 120,
        interval_seconds: float = 0.35,
        max_updates: int = 12,
    ) -> int:
        """Preview validated text through ephemeral drafts, then persist it once.

        Draft delivery is deliberately best-effort: it has no durable business
        effect and must never prevent the authorized final ``sendMessage``. The
        final call retains the existing unknown-outcome and retry semantics.
        """
        if draft_id == 0:
            raise ValueError("draft_id must be non-zero")
        if not 1 <= chunk_chars <= 4096:
            raise ValueError("chunk_chars must be between 1 and 4096")
        if interval_seconds < 0:
            raise ValueError("interval_seconds cannot be negative")
        if not 1 <= max_updates <= 20:
            raise ValueError("max_updates must be between 1 and 20")

        try:
            prefixes = _streaming_prefixes(text, chunk_chars, max_updates)
            # Telegram renders empty text as its localized “Thinking…” state.
            await self._send_text_draft(
                token=token,
                chat_id=chat_id,
                draft_id=draft_id,
                text="",
            )
            for prefix in prefixes:
                await self._sleep(interval_seconds)
                await self._send_text_draft(
                    token=token,
                    chat_id=chat_id,
                    draft_id=draft_id,
                    text=prefix,
                )
        except ApplicationError as exc:
            # A preview is ephemeral and optional. The complete message below
            # is still safe to send and remains the only durable side effect.
            logger.warning(
                "Telegram live draft unavailable; sending final reply normally",
                extra={
                    "fields": {
                        "draft_id": draft_id,
                        "error_code": exc.code,
                    }
                },
            )

        return await self.send_text(
            token=token,
            business_connection_id=business_connection_id,
            chat_id=chat_id,
            text=text,
        )

    async def _send_text_draft(
        self,
        *,
        token: str,
        chat_id: int,
        draft_id: int,
        text: str,
    ) -> None:
        body = {"chat_id": chat_id, "draft_id": draft_id, "text": text}
        url = f"{self._api_base_url}/bot{token}/sendMessageDraft"
        try:
            if self._client is not None:
                response = await self._client.post(url, json=body, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(
                    trust_env=self._trust_env, proxy=self._proxy_url
                ) as client:
                    response = await client.post(url, json=body, timeout=self._timeout)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ApplicationError(
                "TELEGRAM_DRAFT_UNAVAILABLE",
                "Telegram live draft is temporarily unavailable.",
                503,
            ) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise ApplicationError(
                "TELEGRAM_DRAFT_UNAVAILABLE",
                "Telegram returned an invalid live-draft response.",
                502,
            ) from exc
        if response.status_code >= 400 or data.get("ok") is not True:
            raise ApplicationError(
                "TELEGRAM_DRAFT_UNAVAILABLE",
                "Telegram rejected the live draft.",
                502,
            )


def _streaming_prefixes(text: str, chunk_chars: int, max_updates: int) -> tuple[str, ...]:
    """Return bounded cumulative previews, preferring natural word boundaries."""
    if len(text) <= 24:
        return ()
    prefixes: list[str] = []
    effective_chunk = max(
        16,
        min(chunk_chars, math.ceil(len(text) / 3)),
        math.ceil(len(text) / (max_updates + 1)),
    )
    cursor = effective_chunk
    while cursor < len(text) and len(prefixes) < max_updates:
        boundary = text.rfind(" ", 0, cursor + 1)
        previous_length = len(prefixes[-1]) if prefixes else 0
        if boundary <= previous_length:
            boundary = cursor
        prefix = text[:boundary].rstrip()
        if prefix and (not prefixes or prefix != prefixes[-1]):
            prefixes.append(prefix)
        cursor = boundary + effective_chunk
    return tuple(prefixes)


def telegram_draft_id(response_id: UUID) -> int:
    """Build a stable positive signed-64-bit Telegram draft identifier."""
    value = int.from_bytes(hashlib.sha256(response_id.bytes).digest()[:8], "big")
    return (value & ((1 << 63) - 1)) or 1


def _content_type(message: _BusinessMessage) -> str:
    """Keep Telegram media shape available to downstream creative policy."""
    if message.text is not None:
        return "TEXT"
    media_type = next(
        (
            name
            for name, value in (
                ("PHOTO", message.photo),
                ("VIDEO", message.video),
                ("ANIMATION", message.animation),
                ("DOCUMENT", message.document),
                ("AUDIO", message.audio),
                ("VOICE", message.voice),
            )
            if value is not None
        ),
        None,
    )
    if media_type is not None:
        prefix = "MEDIA_GROUP_" if message.media_group_id is not None else ""
        suffix = "_CAPTION" if message.caption is not None else ""
        return f"{prefix}{media_type}{suffix}"
    return "CAPTION" if message.caption is not None else "OTHER"


def _media_file_id(message: _BusinessMessage) -> str | None:
    media = (
        message.photo[-1] if message.photo else None
    ) or message.document or message.video or message.animation
    if not isinstance(media, dict):
        return None
    value = media.get("file_id")
    return value if isinstance(value, str) and 1 <= len(value) <= 512 else None
