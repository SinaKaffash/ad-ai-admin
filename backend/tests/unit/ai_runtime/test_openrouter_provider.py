import json

import httpx
import pytest

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.provider import ProviderConfig, ProviderRequest
from ad_ops.infrastructure.openrouter import OpenRouterProvider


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
