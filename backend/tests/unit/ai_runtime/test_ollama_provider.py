import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.provider import ProviderConfig, ProviderRequest
from ad_ops.infrastructure.ollama import OllamaProvider, _grammar_schema


@pytest.mark.asyncio
@pytest.mark.parametrize("trust_env", [False, True])
async def test_ollama_client_honors_explicit_proxy_configuration(trust_env: bool) -> None:
    with patch("ad_ops.infrastructure.ollama.httpx.AsyncClient") as constructor:
        client = AsyncMock()
        constructor.return_value.__aenter__.return_value = client
        provider = OllamaProvider(timeout_seconds=120, trust_env=trust_env)
        await provider._post({"model": "qwen3.5:4b"})
    constructor.assert_called_once_with(timeout=120, trust_env=trust_env)
    client.post.assert_awaited_once_with(
        "http://127.0.0.1:11434/api/chat", json={"model": "qwen3.5:4b"}
    )


def test_sampler_omits_length_bound_without_mutating_validation_schema() -> None:
    from ad_ops.domains.ai_runtime.decision import ConversationalDecision

    schema = ConversationalDecision.model_json_schema()
    grammar = _grammar_schema(schema)
    assert "maxLength" not in json.dumps(grammar)
    assert "maxLength" in json.dumps(schema)
    assert "minLength" in json.dumps(grammar)
    assert "maxItems" in json.dumps(grammar)


@pytest.mark.asyncio
async def test_ollama_provider_requests_schema_constrained_non_thinking_json() -> None:
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"intent":"other"}'},
                "prompt_eval_count": 12,
                "eval_count": 4,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OllamaProvider(client=client)
        completion = await provider.complete(
            ProviderRequest(
                prompt_version="test-v1",
                instructions="Classify safely.",
                sections=(PromptSection(name="customer_message_batch", content_json='["hi"]'),),
                output_json_schema={
                    "type": "object",
                    "properties": {"intent": {"type": "string"}},
                    "required": ["intent"],
                },
                config=ProviderConfig(
                    provider="ollama", model="qwen3.5:4b", config_version="ollama-v1"
                ),
            )
        )

    assert captured["stream"] is False
    assert captured["think"] is False
    assert captured["format"] == {
        "type": "object",
        "properties": {"intent": {"type": "string"}},
        "required": ["intent"],
    }
    assert completion.output_json == '{"intent":"other"}'
    assert completion.usage.input_tokens == 12
    assert completion.usage.output_tokens == 4
