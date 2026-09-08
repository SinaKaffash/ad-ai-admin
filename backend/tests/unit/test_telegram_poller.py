import asyncio
import json
import logging
from uuid import uuid4

import httpx
import pytest

from ad_ops.entrypoints import telegram_poller
from ad_ops.infrastructure.config import Settings


@pytest.mark.parametrize("failure_status", [400, 401, 403, 429, 500])
async def test_failed_webhook_delivery_does_not_acknowledge_update(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, failure_status: int
) -> None:
    settings = settings.model_copy(update={"telegram_polling_account_id": uuid4()})
    monkeypatch.setattr(telegram_poller, "get_settings", lambda: settings)
    monkeypatch.setattr(telegram_poller.EnvironmentSecretResolver, "resolve", lambda *_: "test")
    offsets: list[int | None] = []
    deliveries = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal deliveries
        if request.url.path.endswith("getUpdates"):
            offsets.append(json.loads(request.content)["offset"])
            if len(offsets) == 3:
                raise asyncio.CancelledError
            return httpx.Response(200, json={"ok": True, "result": [{"update_id": 10}]})
        deliveries += 1
        return httpx.Response(failure_status if deliveries == 1 else 200)

    async def no_delay(_: float) -> None:
        pass

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        telegram_poller.httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(telegram_poller.asyncio, "sleep", no_delay)
    with pytest.raises(asyncio.CancelledError):
        await telegram_poller.serve()
    assert offsets == [None, None, 11]
    assert deliveries == 2


@pytest.mark.parametrize("stage", ["get_updates", "deliver_webhook"])
@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadError, httpx.ReadTimeout])
async def test_network_recovery_preserves_offsets_and_resets_backoff(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    stage: str,
    error_type: type[httpx.TransportError],
) -> None:
    settings = settings.model_copy(update={"telegram_polling_account_id": uuid4()})
    monkeypatch.setattr(telegram_poller, "get_settings", lambda: settings)
    monkeypatch.setattr(telegram_poller.EnvironmentSecretResolver, "resolve", lambda *_: "test")
    monkeypatch.setattr(telegram_poller.random, "uniform", lambda low, high: high)
    offsets = []
    delays = []
    delivered = []
    attempts = 0
    configurations = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        polling = request.url.path.endswith("getUpdates")
        if polling:
            offsets.append(json.loads(request.content)["offset"])
        if polling == (stage == "get_updates"):
            attempts += 1
            if attempts in {1, 2, 4}:
                raise error_type("sensitive-token-and-customer-data", request=request)
            if attempts == 5:
                raise asyncio.CancelledError
        if polling:
            return httpx.Response(
                200, json={"ok": True, "result": [{"update_id": 10}, {"update_id": 11}]}
            )
        assert request.headers["X-Correlation-ID"] != "unassigned"
        delivered.append(json.loads(request.content)["update_id"])
        return httpx.Response(200)

    async def sleep(delay: float) -> None:
        delays.append(delay)

    client_type = httpx.AsyncClient

    def make_client(**kwargs: object) -> httpx.AsyncClient:
        configurations.append(kwargs)
        return client_type(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(telegram_poller.httpx, "AsyncClient", make_client)
    monkeypatch.setattr(telegram_poller.asyncio, "sleep", sleep)
    with caplog.at_level(logging.INFO), pytest.raises(asyncio.CancelledError):
        await telegram_poller.serve()
    if stage == "get_updates":
        assert offsets == [None, None, None, 12, 12]
        assert delays == [3, 6, 3]
        assert delivered == [10, 11]
        assert "telegram polling recovered" in caplog.text
    else:
        assert offsets == [None, None, None, 11]
        assert delays == [3, 6, 12]
        assert delivered == [10]
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert all(record.fields["stage"] == stage for record in warnings)
    assert "sensitive-token-and-customer-data" not in caplog.text
    assert "sensitive-token-and-customer-data" not in str([r.fields for r in warnings])
    assert configurations[0]["trust_env"] is settings.telegram_polling_trust_env
    assert configurations[1]["trust_env"] is False
    assert configurations[0]["timeout"].read > 20
    assert configurations[0]["timeout"].connect == settings.telegram_http_timeout_seconds
    assert telegram_poller.CORRELATION_ID.get() == "unassigned"


@pytest.mark.parametrize(
    "body", [[], {}, {"parameters": None}, {"parameters": {"retry_after": 90}}]
)
def test_rate_limit_and_configuration_diagnostics(body: object) -> None:
    request = httpx.Request("POST", "https://example.test/botSECRET/getUpdates")
    response = httpx.Response(429, json=body, request=request, headers={"Retry-After": "75"})
    fields = telegram_poller._failure_fields(
        httpx.HTTPStatusError("SECRET", request=request, response=response), "get_updates", 1000
    )
    assert fields["retry_in_seconds"] == (90 if body == {"parameters": {"retry_after": 90}} else 75)
    assert fields["error_code"] == "rate_limited"
    assert "SECRET" not in str(fields)
    response = httpx.Response(409, request=request)
    fields = telegram_poller._failure_fields(
        httpx.HTTPStatusError("SECRET", request=request, response=response), "get_updates", 1
    )
    assert fields["retry_in_seconds"] == 60
    assert fields["error_code"] == "configuration_error"


@pytest.mark.parametrize(
    "result",
    [
        [{"update_id": True}],
        [{"update_id": -1}],
        [{"update_id": 10}, {}],
        [None],
        [{"update_id": 11}, {"update_id": 10}],
    ],
)
async def test_invalid_batch_is_not_delivered_or_acknowledged(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, result: object
) -> None:
    settings = settings.model_copy(update={"telegram_polling_account_id": uuid4()})
    monkeypatch.setattr(telegram_poller, "get_settings", lambda: settings)
    monkeypatch.setattr(telegram_poller.EnvironmentSecretResolver, "resolve", lambda *_: "test")
    offsets = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("getUpdates")
        offsets.append(json.loads(request.content)["offset"])
        if len(offsets) == 2:
            raise asyncio.CancelledError
        return httpx.Response(200, json={"ok": True, "result": result})

    async def sleep(_: float) -> None:
        pass

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        telegram_poller.httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(telegram_poller.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await telegram_poller.serve()
    assert offsets == [None, None]
