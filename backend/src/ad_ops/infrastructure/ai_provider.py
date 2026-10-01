"""Construct the configured AI provider without leaking provider details into domains."""

import logging

from ad_ops.domains.ai_runtime.provider import AIProvider, ProviderConfig
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.failover import FailoverProvider
from ad_ops.infrastructure.ollama import OllamaProvider
from ad_ops.infrastructure.openrouter import OpenAICompatibleProvider, OpenRouterProvider
from ad_ops.infrastructure.secrets import EnvironmentSecretResolver
from ad_ops.shared.errors import ApplicationError

logger = logging.getLogger(__name__)


def build_ai_provider(
    settings: Settings, *, openrouter_models: tuple[str, ...] | None = None
) -> AIProvider:
    if settings.ai_provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.ai_http_timeout_seconds,
            trust_env=settings.ai_trust_env,
        )
    if settings.ai_provider in {"openai_compatible", "openrouter"}:
        attempts: list[tuple[AIProvider, ProviderConfig]] = []
        if settings.ai_provider == "openai_compatible" and settings.ai_primary_model:
            try:
                secret = EnvironmentSecretResolver().resolve(settings.ai_primary_api_key_secret_ref)
            except ApplicationError as exc:
                if exc.code != "SECRET_UNAVAILABLE":
                    raise
                logger.warning(
                    "Primary AI credential unavailable; continuing with configured fallbacks",
                    extra={"fields": {"error_code": exc.code, "provider": "openai_compatible"}},
                )
            else:
                attempts.append(
                    (
                        OpenAICompatibleProvider(
                            secret,
                            endpoint=settings.ai_primary_chat_completions_url,
                            timeout_seconds=settings.ai_http_timeout_seconds,
                            trust_env=settings.ai_trust_env,
                            include_temperature=settings.ai_primary_send_temperature,
                            response_format_mode=settings.ai_primary_response_format,
                            max_output_tokens=settings.ai_primary_max_output_tokens,
                            malformed_response_retries=settings.ai_primary_malformed_response_retries,
                        ),
                        _config("openai_compatible", settings.ai_primary_model or ""),
                    )
                )
        elif settings.ai_provider == "openai_compatible":
            logger.info(
                "Primary AI endpoint skipped because no model is configured",
                extra={
                    "fields": {"provider": "openai_compatible", "reason": "PRIMARY_MODEL_MISSING"}
                },
            )
        if settings.ai_provider == "openai_compatible" and settings.ai_secondary_model:
            secondary_secret_ref = (
                settings.ai_secondary_api_key_secret_ref or settings.ai_primary_api_key_secret_ref
            )
            try:
                secret = EnvironmentSecretResolver().resolve(secondary_secret_ref)
            except ApplicationError as exc:
                if exc.code != "SECRET_UNAVAILABLE":
                    raise
                logger.warning(
                    "Secondary AI credential unavailable; continuing with configured fallbacks",
                    extra={
                        "fields": {
                            "error_code": exc.code,
                            "provider": "openai_compatible_secondary",
                        }
                    },
                )
            else:
                attempts.append(
                    (
                        OpenAICompatibleProvider(
                            secret,
                            endpoint=settings.ai_secondary_chat_completions_url,
                            timeout_seconds=settings.ai_http_timeout_seconds,
                            trust_env=settings.ai_trust_env,
                        ),
                        _config("openai_compatible_secondary", settings.ai_secondary_model),
                    )
                )
        try:
            secret = EnvironmentSecretResolver().resolve(settings.ai_api_key_secret_ref)
        except ApplicationError as exc:
            if exc.code != "SECRET_UNAVAILABLE":
                raise
            logger.warning(
                "OpenRouter credential unavailable; using local AI fallback",
                extra={"fields": {"error_code": exc.code, "provider": "openrouter"}},
            )
        else:
            openrouter = OpenRouterProvider(
                secret,
                timeout_seconds=settings.ai_http_timeout_seconds,
                trust_env=settings.ai_trust_env,
            )
            attempts.extend(
                (openrouter, _config("openrouter", model))
                for model in (openrouter_models or settings.openrouter_model_priority)
            )
        attempts.append(
            (
                OllamaProvider(
                    base_url=settings.ollama_base_url,
                    timeout_seconds=settings.ai_http_timeout_seconds,
                    trust_env=settings.ai_trust_env,
                ),
                _config("ollama", settings.ai_fallback_model),
            )
        )
        return FailoverProvider(
            attempts,
            openrouter_attempt_timeout_seconds=settings.ai_openrouter_attempt_timeout_seconds,
            primary_attempt_timeout_seconds=settings.ai_primary_attempt_timeout_seconds,
            secondary_attempt_timeout_seconds=settings.ai_secondary_attempt_timeout_seconds,
        )
    raise ValueError("AI provider is disabled")


def _config(provider: str, model: str) -> ProviderConfig:
    """Build the per-attempt metadata; request generation owns sampling defaults."""

    return ProviderConfig(provider=provider, model=model, config_version=f"{provider}-v1")
