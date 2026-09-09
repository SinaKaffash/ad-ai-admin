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
