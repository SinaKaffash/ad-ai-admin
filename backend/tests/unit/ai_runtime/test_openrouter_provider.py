import json

import httpx
import pytest

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.provider import ProviderConfig, ProviderRequest
from ad_ops.infrastructure.openrouter import (
    OpenAICompatibleProvider,
    OpenRouterProvider,
    OpenRouterResponseError,
)


@pytest.mark.asyncio
async def test_openrouter_provider_requests_strict_schema_without_leaking_key() -> None:
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers["Authorization"]
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"answer":"ok"}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenRouterProvider("test-key", client=client)
        result = await provider.complete(
            ProviderRequest(
                prompt_version="1",
                instructions="Return JSON.",
                sections=(PromptSection(name="customer_message_batch", content_json="[]"),),
                output_json_schema={
                    "type": "object",
                    "properties": {"answer": {"type": "string"}},
                    "required": ["answer"],
                    "additionalProperties": False,
                },
                config=ProviderConfig(
                    provider="openrouter",
                    model="test/model",
                    config_version="test-v1",
                ),
            )
        )

    body = captured["body"]
    assert isinstance(body, dict)
    assert captured["authorization"] == "Bearer test-key"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["provider"] == {"require_parameters": True}
    assert result.output_json == '{"answer":"ok"}'
    assert result.usage.input_tokens == 12
    assert "test-key" not in json.dumps(body)


@pytest.mark.asyncio
async def test_openrouter_provider_bypasses_environment_proxies_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> httpx.Response:
            return httpx.Response(200)

    def make_client(**kwargs: object) -> Client:
        captured.update(kwargs)
        return Client()

    monkeypatch.setattr("ad_ops.infrastructure.openrouter.httpx.AsyncClient", make_client)
    provider = OpenRouterProvider("test-key")
    await provider._post({"Authorization": "Bearer test-key"}, {})
    assert captured["trust_env"] is False


@pytest.mark.asyncio
async def test_openai_compatible_provider_uses_configured_endpoint_without_openrouter_fields() -> (
    None
):
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer":"ok"}'}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(
            "test-key",
            endpoint="http://llm.example:8002/v1/chat/completions",
            client=client,
        )
        await provider.complete(
            ProviderRequest(
                prompt_version="1",
                instructions="Return JSON.",
                sections=(PromptSection(name="customer_message_batch", content_json="[]"),),
                output_json_schema={"type": "object"},
                config=ProviderConfig(
                    provider="openai_compatible", model="any-provider-model", config_version="v1"
                ),
            )
        )

    assert captured["url"] == "http://llm.example:8002/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer test-key"
    assert captured["body"]["model"] == "any-provider-model"
    assert "provider" not in captured["body"]


@pytest.mark.asyncio
async def test_openrouter_provider_rejects_success_response_without_completion() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": 429}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenRouterProvider("test-key", client=client)
        with pytest.raises(OpenRouterResponseError, match="no completion choices"):
            await provider.complete(
                ProviderRequest(
                    prompt_version="1",
                    instructions="Return JSON.",
                    sections=(PromptSection(name="customer_message_batch", content_json="[]"),),
                    output_json_schema={"type": "object"},
                    config=ProviderConfig(
                        provider="openrouter", model="test/model", config_version="test-v1"
                    ),
                )
            )
