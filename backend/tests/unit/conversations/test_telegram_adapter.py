from pathlib import Path

import httpx
import pytest

from ad_ops.domains.conversations.entities import (
    ConnectionChanged,
    EventKind,
    MessageChanged,
    MessagesDeleted,
)
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter
from ad_ops.shared.errors import ApplicationError

FIXTURES = Path(__file__).parents[2] / "fixtures" / "telegram"


@pytest.mark.parametrize(
    ("filename", "kind", "event_type"),
    [
        ("business_connection.json", EventKind.CONNECTION_UPDATED, ConnectionChanged),
        ("new_message.json", EventKind.MESSAGE_NEW, MessageChanged),
        ("edited_message.json", EventKind.MESSAGE_EDITED, MessageChanged),
        ("deleted_messages.json", EventKind.MESSAGES_DELETED, MessagesDeleted),
    ],
)
def test_fixture_is_normalized_without_telegram_types(filename, kind, event_type) -> None:
    result = TelegramBusinessAdapter().normalize((FIXTURES / filename).read_bytes())

    assert result.kind is kind
    assert isinstance(result.event, event_type)
    assert result.event.__class__.__module__.startswith("ad_ops.domains.conversations")


def test_malformed_fixture_has_stable_safe_error() -> None:
    with pytest.raises(ApplicationError) as caught:
        TelegramBusinessAdapter().normalize((FIXTURES / "malformed.json").read_bytes())
    assert caught.value.code == "TELEGRAM_WEBHOOK_INVALID"
    assert "not-an-integer" not in caught.value.message


@pytest.mark.asyncio
async def test_outbound_contract_includes_business_connection() -> None:
    seen = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 987}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        adapter = TelegramBusinessAdapter(api_base_url="https://telegram.invalid", client=client)
        message_id = await adapter.send_text(
            token="secret-token", business_connection_id="bc_123", chat_id=998877, text="reply"
        )
    finally:
        await client.aclose()

    assert message_id == 987
    assert seen["url"].endswith("/botsecret-token/sendMessage")
    assert '"business_connection_id":"bc_123"' in seen["body"]


@pytest.mark.asyncio
async def test_outbound_rejection_is_safe() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"ok": False, "description": "sensitive upstream text"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client)
        with pytest.raises(ApplicationError) as caught:
            await adapter.send_text(
                token="token", business_connection_id="bc", chat_id=1, text="reply"
            )
    assert caught.value.code == "TELEGRAM_API_REJECTED"
    assert "sensitive" not in caught.value.message
