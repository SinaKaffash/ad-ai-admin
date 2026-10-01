import pytest
from pydantic import ValidationError

from ad_ops.infrastructure.config import Settings, get_settings


def valid_settings(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": "postgresql+psycopg://user:password@postgres/test",
        "rabbitmq_url": "amqp://user:password@rabbitmq:5672//",
        "redis_url": "redis://redis:6379/0",
        "s3_endpoint_url": "http://minio:9000",
        "s3_bucket": "test-private",
        "s3_access_key": "access-key",
        "s3_secret_key": "secret-key-long",
        "object_storage_backend": "s3",
        "telegram_polling_account_id": None,
        "session_hmac_key": "session-hmac-key-at-least-32-bytes",
        "audit_hash_key": "audit-hash-key-at-least-32-bytes",
        "telegram_webhook_hmac_key": "telegram-webhook-key-at-least-32-bytes",
        "session_cookie_secure": False,
        # Keep tests deterministic even if a developer's local .env overrides
        # the deployment defaults.
        "ai_http_timeout_seconds": 120,
        "ai_openrouter_attempt_timeout_seconds": 90,
    }
    values.update(overrides)
    return values


def test_required_configuration_is_accepted() -> None:
    settings = Settings.model_validate(valid_settings())

    assert settings.environment == "test"
    assert settings.database_url.get_secret_value().startswith("postgresql+psycopg://")
    assert "password" not in repr(settings)
    assert settings.telegram_http_trust_env is False
    assert settings.telegram_http_proxy_url is None
    assert settings.telegram_streaming_enabled is False


def test_local_task_backend_and_ollama_are_accepted() -> None:
    settings = Settings.model_validate(
        valid_settings(
            task_backend="local",
            ai_provider="ollama",
            ai_model="qwen3.5:9b",
            ollama_base_url="http://127.0.0.1:11434/",
        )
    )

    assert settings.task_backend == "local"
    assert settings.ollama_base_url == "http://127.0.0.1:11434"


def test_explicit_telegram_proxy_is_validated_and_redacted() -> None:
    settings = Settings.model_validate(
        valid_settings(telegram_http_proxy_url="http://proxy-user:proxy-secret@proxy.test:8080/")
    )

    assert settings.telegram_http_proxy_url is not None
    assert settings.telegram_http_proxy_url.get_secret_value() == (
        "http://proxy-user:proxy-secret@proxy.test:8080"
    )
    assert "proxy-secret" not in repr(settings)


def test_openrouter_model_priority_and_local_fallback_are_configurable() -> None:
    settings = Settings.model_validate(
        valid_settings(
            ai_provider="openrouter",
            ai_openrouter_models="first/model, second/model ",
            ai_fallback_model="qwen3.5:9b",
        )
    )

    assert settings.ai_openrouter_models == "first/model,second/model"
    assert settings.openrouter_model_priority == ("first/model", "second/model")


def test_openai_compatible_provider_requires_an_explicit_primary_model() -> None:
    with pytest.raises(ValidationError, match="ai_primary_model is required"):
        Settings.model_validate(
            valid_settings(ai_provider="openai_compatible", ai_primary_model="")
        )


def test_openai_compatible_provider_preserves_the_configured_primary_model() -> None:
    settings = Settings.model_validate(
        valid_settings(ai_provider="openai_compatible", ai_primary_model="gemma-3-27b-it")
    )

    assert settings.ai_primary_model == "gemma-3-27b-it"
    assert settings.ai_fallback_model == "qwen3.5:9b"


def test_default_api_chain_uses_gpt5_nano_for_both_compatible_endpoints() -> None:
    settings = Settings.model_validate(valid_settings(ai_provider="openai_compatible"))

    assert settings.ai_primary_model == "openai/gpt-5-nano"
    assert settings.ai_secondary_model == "openai/gpt-5-nano"
    assert settings.ai_primary_max_output_tokens == 8192
    assert settings.ai_primary_malformed_response_retries == 1


def test_secondary_openai_compatible_endpoint_is_independently_configurable() -> None:
    settings = Settings.model_validate(
        valid_settings(
            ai_provider="openai_compatible",
            ai_primary_model="openai/gpt-5-nano",
            ai_secondary_chat_completions_url="http://127.0.0.1:8002/v1/chat/completions/",
            ai_secondary_model="gemma-3-27b-it",
            ai_secondary_api_key_secret_ref="env:SECONDARY_LLM_API_KEY",
        )
    )

    assert settings.ai_secondary_chat_completions_url == "http://127.0.0.1:8002/v1/chat/completions"
    assert settings.ai_secondary_model == "gemma-3-27b-it"


def test_role_specific_openrouter_priorities_fall_back_to_the_shared_list() -> None:
    settings = Settings.model_validate(
        valid_settings(
            ai_provider="openrouter",
            ai_openrouter_models="shared/first,shared/second",
            ai_routing_openrouter_models="router/first,router/second",
            ai_customer_openrouter_models="writer/first",
        )
    )

    assert settings.routing_openrouter_model_priority == ("router/first", "router/second")
    assert settings.customer_openrouter_model_priority == ("writer/first",)
    assert settings.model_copy(
        update={"ai_routing_openrouter_models": None}
    ).routing_openrouter_model_priority == ("shared/first", "shared/second")


def test_empty_optional_role_specific_openrouter_priorities_use_the_shared_list() -> None:
    settings = Settings.model_validate(
        valid_settings(
            ai_openrouter_models="shared/first,shared/second",
            ai_routing_openrouter_models="",
            ai_customer_openrouter_models="  ",
        )
    )

    assert settings.routing_openrouter_model_priority == ("shared/first", "shared/second")
    assert settings.customer_openrouter_model_priority == ("shared/first", "shared/second")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "sqlite:///local.db"),
        ("rabbitmq_url", "https://rabbitmq.example.test"),
        ("redis_url", "memcached://cache:11211"),
        ("s3_endpoint_url", "minio:9000"),
        ("telegram_http_proxy_url", "socks5://proxy.example.test:1080"),
        ("ollama_base_url", "127.0.0.1:11434"),
        ("s3_bucket", "INVALID_BUCKET"),
        ("session_hmac_key", "too-short"),
        ("audit_hash_key", "too-short"),
        ("telegram_webhook_hmac_key", "too-short"),
        ("inventory_hold_ttl_seconds", 30),
        ("inbound_quiet_window_seconds", 46),
        ("inbound_max_aggregation_seconds", 46),
        ("response_max_attempts", 0),
        ("response_sending_timeout_seconds", 29),
        ("receipt_max_bytes", 100),
        ("receipt_access_ttl_seconds", 901),
        ("publication_max_attempts", 0),
        ("publication_retry_base_seconds", 0),
        ("ai_openrouter_models", "first,first"),
        ("ai_openrouter_attempt_timeout_seconds", 0),
        ("ai_primary_malformed_response_retries", 3),
    ],
)
def test_invalid_dependency_configuration_is_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(valid_settings(**{field: value}))


def test_missing_required_configuration_is_rejected() -> None:
    values = valid_settings()
    del values["database_url"]

    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_quiet_window_cannot_exceed_aggregation_limit() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(
            valid_settings(inbound_quiet_window_seconds=13, inbound_max_aggregation_seconds=12)
        )


def test_openrouter_attempt_timeout_cannot_exceed_http_timeout() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(
            valid_settings(ai_http_timeout_seconds=20, ai_openrouter_attempt_timeout_seconds=21)
        )


def test_openrouter_defaults_allow_a_ninety_second_model_attempt() -> None:
    settings = Settings.model_validate(valid_settings())

    assert settings.ai_openrouter_attempt_timeout_seconds == 90
    assert settings.ai_http_timeout_seconds >= 90


def test_publication_retry_base_cannot_exceed_cap() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(
            valid_settings(publication_retry_base_seconds=10, publication_retry_cap_seconds=5)
        )


def test_unavailable_recovery_attempts_cannot_be_lower_than_normal_attempts() -> None:
    with pytest.raises(ValidationError, match="unavailable recovery attempts"):
        Settings.model_validate(
            valid_settings(response_max_attempts=4, response_unavailable_recovery_max_attempts=3)
        )


def test_settings_load_from_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in valid_settings().items():
        if value is not None:
            monkeypatch.setenv(f"AD_OPS_{key.upper()}", str(value))

    settings = get_settings()

    assert settings.environment == "test"
    assert settings.s3_bucket == "test-private"


def test_production_rejects_placeholders_and_insecure_object_storage() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(
            valid_settings(
                environment="production",
                s3_endpoint_url="http://objects.example.test",
                s3_secret_key="replace-with-secret",
                session_cookie_secure=False,
            )
        )


def test_production_rejects_plaintext_dependency_transports() -> None:
    with pytest.raises(ValidationError) as rejected:
        Settings.model_validate(
            valid_settings(
                environment="production",
                database_url="postgresql+psycopg://user:password@db/service",
                rabbitmq_url="amqp://user:password@rabbitmq//",
                redis_url="redis://redis/0",
                s3_endpoint_url="https://objects.example.test",
                session_cookie_secure=True,
            )
        )

    messages = str(rejected.value)
    assert "PostgreSQL must use sslmode=verify-full" in messages


def test_production_accepts_verified_encrypted_dependency_transports() -> None:
    settings = Settings.model_validate(
        valid_settings(
            environment="production",
            database_url=(
                "postgresql+psycopg://user:password@db.example.test/service?sslmode=verify-full"
            ),
            rabbitmq_url="amqps://user:password@rabbitmq.example.test//",
            redis_url="rediss://redis.example.test/0",
            s3_endpoint_url="https://objects.example.test",
            session_cookie_secure=True,
        )
    )

    assert settings.environment == "production"
