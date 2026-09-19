import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from ad_ops.domains.conversations.entities import (
    ConnectionChanged,
    EventKind,
    MessageChanged,
    MessagesDeleted,
)
from ad_ops.infrastructure.telegram import (
    TelegramBusinessAdapter,
    _streaming_prefixes,
    telegram_draft_id,
)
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


@pytest.mark.parametrize(
    ("message", "expected_content_type"),
    [
        ({"photo": [{"file_id": "photo"}], "caption": "متن تبلیغ"}, "PHOTO_CAPTION"),
        ({"video": {"file_id": "video"}}, "VIDEO"),
        (
            {
                "photo": [{"file_id": "photo"}],
                "caption": "متن تبلیغ",
                "media_group_id": "album-1",
            },
            "MEDIA_GROUP_PHOTO_CAPTION",
        ),
    ],
)
def test_media_messages_preserve_type_for_creative_screening(
    message: dict[str, object], expected_content_type: str
) -> None:
    payload = {
        "update_id": 2001,
        "business_message": {
            "message_id": 45,
            "business_connection_id": "bc_123",
            "date": 1767225600,
            "chat": {"id": 998877, "type": "private"},
            "from": {"id": 445566, "is_bot": False, "first_name": "Customer"},
            **message,
        },
    }

    result = TelegramBusinessAdapter().normalize(json.dumps(payload).encode())

    assert isinstance(result.event, MessageChanged)
    assert result.event.content_type == expected_content_type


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


@pytest.mark.asyncio
async def test_connection_failure_is_retryable_without_claiming_delivery() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client)
        with pytest.raises(ApplicationError) as caught:
            await adapter.send_text(
                token="token", business_connection_id="bc", chat_id=1, text="reply"
            )

    assert caught.value.code == "TELEGRAM_API_UNAVAILABLE"


@pytest.mark.asyncio
async def test_explicit_proxy_is_passed_to_the_http_client() -> None:
    seen: dict[str, object] = {}

    class CapturingClient:
        async def __aenter__(self) -> "CapturingClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *_: object, **__: object) -> httpx.Response:
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 123}})

    original_client = httpx.AsyncClient

    def capture_client(*args: object, **kwargs: object) -> CapturingClient:
        seen.update(kwargs)
        return CapturingClient()

    httpx.AsyncClient = capture_client  # type: ignore[assignment,misc]
    try:
        message_id = await TelegramBusinessAdapter(
            proxy_url="http://proxy.test:8080", trust_env=False
        ).send_text(token="token", business_connection_id="bc", chat_id=1, text="reply")
    finally:
        httpx.AsyncClient = original_client  # type: ignore[assignment,misc]

    assert message_id == 123
    assert seen == {"trust_env": False, "proxy": "http://proxy.test:8080"}


@pytest.mark.asyncio
async def test_rate_limit_is_retryable() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"ok": False, "description": "Too Many Requests"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client)
        with pytest.raises(ApplicationError) as caught:
            await adapter.send_text(
                token="token", business_connection_id="bc", chat_id=1, text="reply"
            )

    assert caught.value.code == "TELEGRAM_API_RATE_LIMITED"


@pytest.mark.asyncio
async def test_malformed_success_response_is_treated_as_ambiguous() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client)
        with pytest.raises(ApplicationError) as caught:
            await adapter.send_text(
                token="token", business_connection_id="bc", chat_id=1, text="reply"
            )

    assert caught.value.code == "TELEGRAM_SEND_OUTCOME_UNKNOWN"


def test_streaming_prefixes_are_cumulative_natural_and_bounded() -> None:
    text = "این یک پاسخ بلند و دوستانه برای بررسی رفتار پخش زنده تلگرام است. " * 20

    prefixes = _streaming_prefixes(text, chunk_chars=32, max_updates=5)

    assert 1 <= len(prefixes) <= 5
    assert all(text.startswith(prefix) for prefix in prefixes)
    assert list(prefixes) == sorted(prefixes, key=len)
    assert all(not prefix.endswith(" ") for prefix in prefixes)
    assert prefixes[-1] != text


def test_draft_id_is_stable_nonzero_and_signed_64_bit() -> None:
    response_id = uuid4()

    first = telegram_draft_id(response_id)

    assert first == telegram_draft_id(response_id)
    assert 1 <= first < 2**63


@pytest.mark.asyncio
async def test_streamed_reply_uses_ephemeral_drafts_then_one_business_message() -> None:
    requests: list[tuple[str, dict[str, object]]] = []
    sleeps: list[float] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        requests.append((request.url.path, body))
        if request.url.path.endswith("/sendMessageDraft"):
            return httpx.Response(200, json={"ok": True, "result": True})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 321}})

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)

    text = "سلام و وقت بخیر. این پاسخ به صورت زنده نمایش داده می‌شود و سپس ثبت خواهد شد."
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client, sleeper=sleeper)
        message_id = await adapter.send_text_streamed(
            token="secret",
            business_connection_id="bc_123",
            chat_id=998877,
            text=text,
            draft_id=777,
            chunk_chars=24,
            interval_seconds=0.35,
            max_updates=4,
        )

    assert message_id == 321
    draft_bodies = [body for path, body in requests if path.endswith("/sendMessageDraft")]
    final_bodies = [body for path, body in requests if path.endswith("/sendMessage")]
    assert draft_bodies[0] == {"chat_id": 998877, "draft_id": 777, "text": ""}
    assert all("business_connection_id" not in body for body in draft_bodies)
    assert all(text.startswith(str(body["text"])) for body in draft_bodies[1:])
    assert final_bodies == [
        {"business_connection_id": "bc_123", "chat_id": 998877, "text": text}
    ]
    assert sleeps == [0.35] * (len(draft_bodies) - 1)


@pytest.mark.asyncio
async def test_draft_rejection_degrades_to_normal_final_reply() -> None:
    paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/sendMessageDraft"):
            return httpx.Response(400, json={"ok": False, "description": "unsupported"})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 654}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TelegramBusinessAdapter(client=client)
        message_id = await adapter.send_text_streamed(
            token="secret",
            business_connection_id="bc_123",
            chat_id=998877,
            text="پاسخ نهایی",
            draft_id=778,
        )

    assert message_id == 654
    assert paths == ["/botsecret/sendMessageDraft", "/botsecret/sendMessage"]
