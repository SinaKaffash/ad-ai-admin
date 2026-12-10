import asyncio
import sys
from collections.abc import Iterator

import pytest

from ad_ops.infrastructure.config import Settings, get_settings

if sys.platform == "win32":
    # psycopg async does not support Windows' default ProactorEventLoop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture(autouse=True)
def isolate_settings_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in (
        "AD_OPS_DATABASE_URL",
        "AD_OPS_RABBITMQ_URL",
        "AD_OPS_REDIS_URL",
        "AD_OPS_S3_ENDPOINT_URL",
        "AD_OPS_S3_BUCKET",
        "AD_OPS_S3_ACCESS_KEY",
        "AD_OPS_S3_SECRET_KEY",
        "AD_OPS_OBJECT_STORAGE_BACKEND",
        "AD_OPS_LOCAL_STORAGE_PATH",
        "AD_OPS_PUBLIC_API_BASE_URL",
        "AD_OPS_SESSION_HMAC_KEY",
        "AD_OPS_AUDIT_HASH_KEY",
        "AD_OPS_TELEGRAM_WEBHOOK_HMAC_KEY",
        "AD_OPS_TASK_BACKEND",
        "AD_OPS_AI_PROVIDER",
        "AD_OPS_AI_MODEL",
        "AD_OPS_AI_OPENROUTER_MODELS",
        "AD_OPS_AI_FALLBACK_MODEL",
        "AD_OPS_AI_API_KEY_SECRET_REF",
        "AD_OPS_AI_PRIMARY_CHAT_COMPLETIONS_URL",
        "AD_OPS_AI_PRIMARY_MODEL",
        "AD_OPS_AI_PRIMARY_API_KEY_SECRET_REF",
        "AD_OPS_AI_PRIMARY_ATTEMPT_TIMEOUT_SECONDS",
        "AD_OPS_AI_PRIMARY_SEND_TEMPERATURE",
        "AD_OPS_AI_PRIMARY_RESPONSE_FORMAT",
        "AD_OPS_AI_PRIMARY_MAX_OUTPUT_TOKENS",
        "AD_OPS_AI_PRIMARY_MALFORMED_RESPONSE_RETRIES",
        "AD_OPS_AI_SECONDARY_CHAT_COMPLETIONS_URL",
        "AD_OPS_AI_SECONDARY_MODEL",
        "AD_OPS_AI_SECONDARY_MODEL",
        "AD_OPS_AI_SECONDARY_API_KEY_SECRET_REF",
        "AD_OPS_AI_SECONDARY_ATTEMPT_TIMEOUT_SECONDS",
        "AD_OPS_AI_HTTP_TIMEOUT_SECONDS",
        "AD_OPS_AI_OPENROUTER_ATTEMPT_TIMEOUT_SECONDS",
        "AD_OPS_AI_TRUST_ENV",
        "AD_OPS_OLLAMA_BASE_URL",
        "AD_OPS_INVENTORY_HOLD_TTL_SECONDS",
        "AD_OPS_INBOUND_QUIET_WINDOW_SECONDS",
        "AD_OPS_INBOUND_MAX_AGGREGATION_SECONDS",
        "AD_OPS_RESPONSE_MAX_ATTEMPTS",
        "AD_OPS_RESPONSE_RETRY_BASE_SECONDS",
        "AD_OPS_RESPONSE_RETRY_CAP_SECONDS",
        "AD_OPS_RESPONSE_SENDING_TIMEOUT_SECONDS",
        "AD_OPS_RECEIPT_MAX_BYTES",
        "AD_OPS_RECEIPT_ACCESS_TTL_SECONDS",
        "AD_OPS_PRODUCTION_PUBLISHING_ENABLED",
        "AD_OPS_PUBLICATION_MAX_ATTEMPTS",
        "AD_OPS_PUBLICATION_RETRY_BASE_SECONDS",
        "AD_OPS_PUBLICATION_RETRY_CAP_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings.model_validate(
        {
            "environment": "test",
            "service_name": "test",
            "log_level": "CRITICAL",
            "database_url": "postgresql+psycopg://user:password@postgres/test",
            "rabbitmq_url": "amqp://user:password@rabbitmq:5672//",
            "redis_url": "redis://redis:6379/0",
            "s3_endpoint_url": "http://minio:9000",
            "s3_region": "us-east-1",
            "s3_bucket": "test-private",
            "s3_access_key": "test-access-key",
            "s3_secret_key": "test-secret-key-long",
            "object_storage_backend": "s3",
            "session_hmac_key": "test-session-hmac-key-at-least-32-bytes",
            "audit_hash_key": "test-audit-hash-key-at-least-32-bytes",
            "telegram_webhook_hmac_key": "test-telegram-webhook-key-at-least-32-bytes",
            "session_cookie_secure": False,
        }
    )
