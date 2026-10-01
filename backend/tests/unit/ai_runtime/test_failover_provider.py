import asyncio
import logging

import pytest

from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.provider import (
    DeterministicFakeProvider,
    ProviderCompletion,
    ProviderConfig,
    ProviderRequest,
)
from ad_ops.infrastructure.failover import AIProviderFailoverError, FailoverProvider


def _request() -> ProviderRequest:
    return ProviderRequest(
        prompt_version="1",
        instructions="Return JSON.",
        sections=(PromptSection(name="customer_message_batch", content_json="[]"),),
        output_json_schema={"type": "object"},
        config=ProviderConfig(
            provider="openrouter",
            model="preferred",
            config_version="openrouter-v1",
            temperature=0.4,
        ),
    )


def _require_suitable(completion: ProviderCompletion) -> None:
    if completion.output_json != '{"answer":"suitable"}':
        raise ValueError("unsuitable")


@pytest.mark.asyncio
async def test_failover_uses_next_model_and_preserves_sampling_configuration() -> None:
    failed = DeterministicFakeProvider({}, failure=TimeoutError())
    fallback = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    provider = FailoverProvider(
        (
            (
                failed,
                ProviderConfig(
                    provider="openrouter", model="first", config_version="openrouter-v1"
                ),
            ),
            (
                fallback,
                ProviderConfig(provider="ollama", model="qwen3.5:9b", config_version="ollama-v1"),
            ),
        )
    )

    completion = await provider.complete(_request())

    assert len(failed.requests) == 1
    assert fallback.requests[0].config.provider == "ollama"
    assert fallback.requests[0].config.model == "qwen3.5:9b"
    assert fallback.requests[0].config.temperature == 0.4
    assert completion.model == "qwen3.5:9b"


@pytest.mark.asyncio
async def test_failover_attempts_every_openrouter_model_before_local_qwen() -> None:
    first_api = DeterministicFakeProvider({}, failure=TimeoutError())
    second_api = DeterministicFakeProvider({}, failure=ValueError("restricted model"))
    third_api = DeterministicFakeProvider({}, failure=ValueError("invalid JSON"))
    local_qwen = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    provider = FailoverProvider(
        (
            (
                first_api,
                ProviderConfig(provider="openrouter", model="first", config_version="v1"),
            ),
            (
                second_api,
                ProviderConfig(provider="openrouter", model="second", config_version="v1"),
            ),
            (
                third_api,
                ProviderConfig(provider="openrouter", model="third", config_version="v1"),
            ),
            (
                local_qwen,
                ProviderConfig(provider="ollama", model="qwen3.5:9b", config_version="v1"),
            ),
        ),
        openrouter_attempt_timeout_seconds=1,
    )

    completion = await provider.complete(_request())

    assert [len(item.requests) for item in (first_api, second_api, third_api)] == [1, 1, 1]
    assert len(local_qwen.requests) == 1
    assert completion.provider == "ollama"
    assert completion.model == "qwen3.5:9b"


@pytest.mark.asyncio
async def test_failover_tries_secondary_api_before_openrouter_and_local_qwen() -> None:
    primary = DeterministicFakeProvider({}, failure=TimeoutError())
    secondary = DeterministicFakeProvider({}, failure=TimeoutError())
    openrouter = DeterministicFakeProvider({}, failure=TimeoutError())
    local_qwen = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    provider = FailoverProvider(
        (
            (
                primary,
                ProviderConfig(
                    provider="openai_compatible",
                    model="openai/gpt-5-nano",
                    config_version="primary-v1",
                ),
            ),
            (
                secondary,
                ProviderConfig(
                    provider="openai_compatible_secondary",
                    model="local/model",
                    config_version="secondary-v1",
                ),
            ),
            (
                openrouter,
                ProviderConfig(
                    provider="openrouter", model="router/model", config_version="openrouter-v1"
                ),
            ),
            (
                local_qwen,
                ProviderConfig(provider="ollama", model="qwen3.5:9b", config_version="ollama-v1"),
            ),
        ),
    )

    completion = await provider.complete(_request())

    assert [len(item.requests) for item in (primary, secondary, openrouter, local_qwen)] == [
        1,
        1,
        1,
        1,
    ]
    assert completion.provider == "ollama"


@pytest.mark.asyncio
async def test_failover_logs_the_selected_model_and_mechanism(
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = FailoverProvider(
        (
            (
                DeterministicFakeProvider({}, failure=TimeoutError()),
                ProviderConfig(
                    provider="openrouter", model="first", config_version="openrouter-v1"
                ),
            ),
            (
                DeterministicFakeProvider({"[]": '{"answer":"ok"}'}),
                ProviderConfig(provider="ollama", model="qwen3.5:9b", config_version="ollama-v1"),
            ),
        )
    )

    with caplog.at_level(logging.INFO):
        await provider.complete(_request())

    selected = next(
        record for record in caplog.records if record.message == "AI model completion selected"
    )
    assert selected.fields == {
        "provider": "ollama",
        "model": "qwen3.5:9b",
        "attempt": 2,
        "attempt_count": 2,
        "mechanism": "local_qwen_fallback",
    }


@pytest.mark.asyncio
async def test_failover_raises_a_safe_error_after_all_attempts_fail() -> None:
    provider = FailoverProvider(
        (
            (
                DeterministicFakeProvider({}, failure=ValueError("provider detail")),
                ProviderConfig(
                    provider="openrouter", model="first", config_version="openrouter-v1"
                ),
            ),
        )
    )

    with pytest.raises(AIProviderFailoverError, match="all configured AI providers failed"):
        await provider.complete(_request())


@pytest.mark.asyncio
async def test_failover_uses_next_model_when_a_completion_is_unsuitable() -> None:
    unsuitable = DeterministicFakeProvider({"[]": '{"answer":"unsuitable"}'})
    suitable = DeterministicFakeProvider({"[]": '{"answer":"suitable"}'})
    provider = FailoverProvider(
        (
            (
                unsuitable,
                ProviderConfig(
                    provider="openrouter", model="first", config_version="openrouter-v1"
                ),
            ),
            (
                suitable,
                ProviderConfig(
                    provider="openrouter", model="second", config_version="openrouter-v1"
                ),
            ),
        )
    )
    request = _request().model_copy(update={"completion_validator": _require_suitable})

    completion = await provider.complete(request)

    assert len(unsuitable.requests) == 1
    assert completion.model == "second"


@pytest.mark.asyncio
async def test_openrouter_attempt_timeout_advances_to_the_next_model() -> None:
    class SlowProvider:
        async def complete(self, request: ProviderRequest) -> ProviderCompletion:
            await asyncio.sleep(0.05)
            raise AssertionError("the attempt should time out first")

    fallback = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    provider = FailoverProvider(
        (
            (
                SlowProvider(),
                ProviderConfig(provider="openrouter", model="slow", config_version="openrouter-v1"),
            ),
            (
                fallback,
                ProviderConfig(provider="openrouter", model="next", config_version="openrouter-v1"),
            ),
        ),
        openrouter_attempt_timeout_seconds=0.001,
    )

    completion = await provider.complete(_request())

    assert completion.model == "next"


@pytest.mark.asyncio
async def test_failover_rejects_a_completion_with_the_wrong_trace_identity() -> None:
    class WrongIdentityProvider:
        async def complete(self, request: ProviderRequest) -> ProviderCompletion:
            return ProviderCompletion(
                output_json='{"answer":"ok"}',
                provider="openrouter",
                model="not-the-requested-model",
                config_version="openrouter-v1",
                usage={"input_tokens": 1, "output_tokens": 1},
            )

    next_model = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    provider = FailoverProvider(
        (
            (
                WrongIdentityProvider(),
                ProviderConfig(
                    provider="openrouter", model="first", config_version="openrouter-v1"
                ),
            ),
            (
                next_model,
                ProviderConfig(
                    provider="openrouter", model="second", config_version="openrouter-v1"
                ),
            ),
        )
    )

    completion = await provider.complete(_request())

    assert completion.model == "second"
    assert len(next_model.requests) == 1
