import json
from datetime import UTC, datetime
from typing import Any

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
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._client = client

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
            content_type = "TEXT" if message.text is not None else "CAPTION" if text else "OTHER"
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
                async with httpx.AsyncClient() as client:
                    response = await client.post(url, json=body, timeout=self._timeout)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ApplicationError(
                "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                "The reply outcome is unknown and requires human review.",
                503,
            ) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise ApplicationError(
                "TELEGRAM_API_INVALID_RESPONSE", "Telegram returned an invalid response.", 502
            ) from exc
        if response.status_code >= 500:
            raise ApplicationError(
                "TELEGRAM_SEND_OUTCOME_UNKNOWN",
                "The reply outcome is unknown and requires human review.",
                503,
            )
        if response.status_code >= 400 or data.get("ok") is not True:
            raise ApplicationError("TELEGRAM_API_REJECTED", "Telegram rejected the reply.", 502)
        message_id = data.get("result", {}).get("message_id")
        if not isinstance(message_id, int):
            raise ApplicationError(
                "TELEGRAM_API_INVALID_RESPONSE", "Telegram returned an invalid response.", 502
            )
        return message_id
