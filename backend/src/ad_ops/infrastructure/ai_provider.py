"""Construct the configured AI provider without leaking provider details into domains."""

from ad_ops.domains.ai_runtime.provider import AIProvider
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.ollama import OllamaProvider
from ad_ops.infrastructure.openrouter import OpenRouterProvider
from ad_ops.infrastructure.secrets import EnvironmentSecretResolver


def build_ai_provider(settings: Settings) -> AIProvider:
    if settings.ai_provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.ai_http_timeout_seconds,
            trust_env=settings.ai_trust_env,
        )
    if settings.ai_provider == "openrouter":
        secret = EnvironmentSecretResolver().resolve(settings.ai_api_key_secret_ref)
        return OpenRouterProvider(
            secret,
            timeout_seconds=settings.ai_http_timeout_seconds,
            trust_env=settings.ai_trust_env,
        )
    raise ValueError("AI provider is disabled")
