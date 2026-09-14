import pytest

from ad_ops.domains.ai_runtime.provider import DeterministicFakeProvider, ProviderConfig
from ad_ops.infrastructure import ai_provider
from ad_ops.infrastructure.config import Settings
from ad_ops.shared.errors import ApplicationError


def test_missing_openrouter_credential_uses_local_fallback(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(
        ai_provider.EnvironmentSecretResolver,
        "resolve",
        lambda *_: (_ for _ in ()).throw(
            ApplicationError("SECRET_UNAVAILABLE", "credential unavailable", 503)
        ),
    )
    fallback = DeterministicFakeProvider({"[]": '{"answer":"ok"}'})
    monkeypatch.setattr(ai_provider, "OllamaProvider", lambda **_: fallback)

    provider = ai_provider.build_ai_provider(
        settings.model_copy(update={"ai_provider": "openrouter"})
    )

    assert provider._attempts[0][1] == ProviderConfig(
        provider="ollama", model=settings.ai_fallback_model, config_version="ollama-v1"
    )


def test_openrouter_models_are_built_in_configured_order_before_local_fallback(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(ai_provider.EnvironmentSecretResolver, "resolve", lambda *_: "test-key")
    openrouter = DeterministicFakeProvider({})
    local_qwen = DeterministicFakeProvider({})
    monkeypatch.setattr(ai_provider, "OpenRouterProvider", lambda *_args, **_kwargs: openrouter)
    monkeypatch.setattr(ai_provider, "OllamaProvider", lambda **_kwargs: local_qwen)
    configured = settings.model_copy(
        update={
            "ai_provider": "openrouter",
            "ai_openrouter_models": "first/model,second/model,third/model",
            "ai_fallback_model": "qwen3.5:9b",
        }
    )

    provider = ai_provider.build_ai_provider(configured)

    assert [(item.provider, item.model) for _, item in provider._attempts] == [
        ("openrouter", "first/model"),
        ("openrouter", "second/model"),
        ("openrouter", "third/model"),
        ("ollama", "qwen3.5:9b"),
    ]


def test_primary_api_then_openrouter_then_local_qwen_are_built_in_order(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(
        ai_provider.EnvironmentSecretResolver, "resolve", lambda _self, ref: f"key:{ref}"
    )
    primary = DeterministicFakeProvider({})
    openrouter = DeterministicFakeProvider({})
    local_qwen = DeterministicFakeProvider({})
    monkeypatch.setattr(ai_provider, "OpenAICompatibleProvider", lambda *_args, **_kwargs: primary)
    monkeypatch.setattr(ai_provider, "OpenRouterProvider", lambda *_args, **_kwargs: openrouter)
    monkeypatch.setattr(ai_provider, "OllamaProvider", lambda **_kwargs: local_qwen)
    configured = settings.model_copy(
        update={
            "ai_provider": "openai_compatible",
            "ai_primary_model": "deepseek-v4-flash",
            "ai_openrouter_models": "router/first,router/second",
        }
    )

    provider = ai_provider.build_ai_provider(configured)

    assert [(item.provider, item.model) for _, item in provider._attempts] == [
        ("openai_compatible", "deepseek-v4-flash"),
        ("openrouter", "router/first"),
        ("openrouter", "router/second"),
        ("ollama", "qwen3.5:9b"),
    ]


def test_ollama_tag_is_not_used_as_an_openrouter_override(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(ai_provider.EnvironmentSecretResolver, "resolve", lambda *_: "test-key")
    monkeypatch.setattr(ai_provider, "OpenRouterProvider", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(ai_provider, "OllamaProvider", lambda **_kwargs: object())
    configured = settings.model_copy(
        update={
            "ai_provider": "openrouter",
            "ai_model": "qwen3.5:9b",
            "ai_openrouter_models": "provider/first,provider/second",
            "ai_fallback_model": "qwen3.5:9b",
        }
    )

    provider = ai_provider.build_ai_provider(configured)

    assert [(item.provider, item.model) for _, item in provider._attempts] == [
        ("openrouter", "provider/first"),
        ("openrouter", "provider/second"),
        ("ollama", "qwen3.5:9b"),
    ]


def test_role_specific_openrouter_priority_is_preserved_in_attempt_order(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(ai_provider.EnvironmentSecretResolver, "resolve", lambda *_: "test-key")
    monkeypatch.setattr(ai_provider, "OpenRouterProvider", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(ai_provider, "OllamaProvider", lambda **_kwargs: object())
    configured = settings.model_copy(
        update={
            "ai_provider": "openrouter",
            "ai_openrouter_models": "shared/model",
            "ai_routing_openrouter_models": "router/first,router/second",
        }
    )

    provider = ai_provider.build_ai_provider(
        configured,
        openrouter_models=configured.routing_openrouter_model_priority,
    )

    assert [(item.provider, item.model) for _, item in provider._attempts] == [
        ("openrouter", "router/first"),
        ("openrouter", "router/second"),
        ("ollama", configured.ai_fallback_model),
    ]
