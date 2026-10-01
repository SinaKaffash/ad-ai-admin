"""Ordered, read-only failover for structured AI completions."""

import asyncio
import logging
import time
from collections.abc import Sequence

from ad_ops.domains.ai_runtime.provider import (
    AIProvider,
    ProviderCompletion,
    ProviderConfig,
    ProviderRequest,
)

logger = logging.getLogger(__name__)


class AIProviderFailoverError(RuntimeError):
    """No configured provider could produce a usable completion."""


class FailoverProvider:
    """Try independently configured providers in order without exposing failure details.

    Completion generation is read-only.  Each attempt receives its own immutable
    model configuration, which means the returned trace identifies the model that
    actually generated the decision instead of merely the preferred model.
    """

    def __init__(
        self,
        attempts: Sequence[tuple[AIProvider, ProviderConfig]],
        *,
        openrouter_attempt_timeout_seconds: float = 30.0,
        primary_attempt_timeout_seconds: float = 30.0,
        secondary_attempt_timeout_seconds: float = 30.0,
    ) -> None:
        if not attempts:
            raise ValueError("at least one AI provider attempt is required")
        if openrouter_attempt_timeout_seconds <= 0:
            raise ValueError("OpenRouter attempt timeout must be positive")
        if primary_attempt_timeout_seconds <= 0:
            raise ValueError("primary AI attempt timeout must be positive")
        if secondary_attempt_timeout_seconds <= 0:
            raise ValueError("secondary AI attempt timeout must be positive")
        self._attempts = tuple(attempts)
        self._openrouter_attempt_timeout_seconds = openrouter_attempt_timeout_seconds
        self._primary_attempt_timeout_seconds = primary_attempt_timeout_seconds
        self._secondary_attempt_timeout_seconds = secondary_attempt_timeout_seconds

    async def complete(self, request: ProviderRequest) -> ProviderCompletion:
        last_error: Exception | None = None
        total_attempts = len(self._attempts)
        for attempt_number, (provider, identity) in enumerate(self._attempts, start=1):
            started = time.perf_counter()
            try:
                logger.info(
                    "AI model attempt started",
                    extra={
                        "fields": {
                            "provider": identity.provider,
                            "model": identity.model,
                            "attempt": attempt_number,
                            "attempt_count": total_attempts,
                            "mechanism": _selection_mechanism(identity.provider, attempt_number),
                        }
                    },
                )
                config = request.config.model_copy(
                    update={
                        "provider": identity.provider,
                        "model": identity.model,
                        "config_version": identity.config_version,
                    }
                )
                attempt_request = request.model_copy(update={"config": config})
                completion = await self._complete_attempt(
                    provider, attempt_request, identity.provider
                )
                self._validate_completion_identity(completion, identity)
                if request.completion_validator is not None:
                    request.completion_validator(completion)
                logger.info(
                    "AI model completion selected",
                    extra={
                        "fields": {
                            "provider": identity.provider,
                            "model": identity.model,
                            "attempt": attempt_number,
                            "attempt_count": total_attempts,
                            "mechanism": _selection_mechanism(identity.provider, attempt_number),
                        }
                    },
                )
                return completion.model_copy(
                    update={"mechanism": _selection_mechanism(identity.provider, attempt_number)}
                )
            except Exception as exc:  # network, quota, model and malformed-output failures
                last_error = exc
                logger.warning(
                    "AI model attempt rejected; trying fallback",
                    extra={
                        "fields": {
                            "provider": identity.provider,
                            "model": identity.model,
                            "attempt": attempt_number,
                            "attempt_count": total_attempts,
                            "mechanism": _failure_mechanism(identity.provider),
                            "error_type": type(exc).__name__,
                            "elapsed_ms": round((time.perf_counter() - started) * 1000),
                            "http_status": _http_status(exc),
                        }
                    },
                )
        raise AIProviderFailoverError("all configured AI providers failed") from last_error

    async def _complete_attempt(
        self, provider: AIProvider, request: ProviderRequest, provider_name: str
    ) -> ProviderCompletion:
        timeout = (
            self._openrouter_attempt_timeout_seconds
            if provider_name == "openrouter"
            else self._primary_attempt_timeout_seconds
            if provider_name == "openai_compatible"
            else self._secondary_attempt_timeout_seconds
            if provider_name == "openai_compatible_secondary"
            else None
        )
        if timeout is not None:
            return await asyncio.wait_for(provider.complete(request), timeout=timeout)
        return await provider.complete(request)

    @staticmethod
    def _validate_completion_identity(
        completion: ProviderCompletion, expected: ProviderConfig
    ) -> None:
        """Reject a completion whose trace does not match the attempted model.

        Provider adapters must report the request configuration verbatim.  Keeping
        this boundary here prevents a bad adapter response from being recorded as
        an unrelated model or provider, and lets the next configured attempt run.
        """

        actual = (completion.provider, completion.model, completion.config_version)
        required = (expected.provider, expected.model, expected.config_version)
        if actual != required:
            raise ValueError("provider completion identity did not match requested model")


def _selection_mechanism(provider: str, attempt_number: int) -> str:
    if provider == "ollama":
        return "local_qwen_fallback"
    if attempt_number == 1:
        return "primary_api"
    if provider == "openai_compatible_secondary":
        return "secondary_api_fallback"
    if provider == "openrouter":
        return "openrouter_fallback"
    return "api_model_failover"


def _failure_mechanism(provider: str) -> str:
    return "local_qwen_fallback_failed" if provider == "ollama" else "api_model_failover"


def _http_status(exc: Exception) -> int | None:
    """Return only a safe status code; provider bodies can contain customer data."""

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    return status_code if isinstance(status_code, int) else None
