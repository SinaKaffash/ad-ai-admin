"""Validated process configuration loaded from environment variables."""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
AiProvider = Literal["disabled", "openai_compatible", "openrouter", "ollama"]
TaskBackend = Literal["local", "rabbitmq"]
ObjectStorageBackend = Literal["local", "s3"]


class Settings(BaseSettings):
    """Settings common to all backend process entry points.

    Connection URLs are secret values so their representations cannot disclose credentials.
    Every dependency is required because every deployed process uses the same validated
    configuration contract, even when it does not connect until readiness or task execution.
    """

    model_config = SettingsConfigDict(
        env_prefix="AD_OPS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Environment = "development"
    service_name: str = "ad-ops"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    database_url: SecretStr
    rabbitmq_url: SecretStr
    redis_url: SecretStr
    task_backend: TaskBackend = "rabbitmq"

    s3_endpoint_url: str
    s3_region: str = "us-east-1"
    s3_bucket: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    object_storage_backend: ObjectStorageBackend = "s3"
    local_storage_path: str = ".local/storage"
    public_api_base_url: str = "http://127.0.0.1:8000"

    session_hmac_key: SecretStr
    audit_hash_key: SecretStr
    telegram_webhook_hmac_key: SecretStr
    telegram_api_base_url: str = "https://api.telegram.org"
    telegram_http_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    # Do not inherit HTTP(S)_PROXY by default. A local development proxy or a
    # stale corporate proxy must not silently become the Telegram delivery path.
    telegram_http_trust_env: bool = False
    # Telegram can require a dedicated, organization-approved egress proxy in
    # networks that block direct access. This remains a secret because proxy
    # URLs may contain credentials.
    telegram_http_proxy_url: SecretStr | None = None
    # sendMessageDraft is an optional Telegram capability and is not available
    # for every connected business bot. Keep durable sendMessage delivery as
    # the production default; operators may explicitly opt into previews.
    telegram_streaming_enabled: bool = False
    telegram_streaming_chunk_chars: int = Field(default=120, ge=32, le=512)
    telegram_streaming_interval_seconds: float = Field(default=0.35, ge=0.25, le=2.0)
    telegram_streaming_max_updates: int = Field(default=12, ge=1, le=15)
    telegram_webhook_max_bytes: int = Field(default=262_144, ge=1024, le=1_048_576)
    telegram_polling_account_id: UUID | None = None
    telegram_polling_trust_env: bool = False
    telegram_polling_token_secret_ref: str = "env:TELEGRAM_BOT_TOKEN_SANDBOX"
    telegram_polling_webhook_secret_ref: str = "env:TELEGRAM_WEBHOOK_SECRET_SANDBOX"
    ai_provider: AiProvider = "disabled"
    ai_model: str = "google/gemma-4-31b-it:free"
    ai_openrouter_models: str = "google/gemma-4-31b-it:free,nvidia/nemotron-3-ultra-550b-a55b:free"
    ai_fallback_model: str = "qwen3.5:9b"
    # The lead uses this economical tier only for ambiguous routing.  The
    # customer tier is used for every outbound AI message.
    ai_routing_model: str = "qwen3.5:9b"
    ai_customer_model: str | None = None
    # Optional role-specific OpenRouter priorities. When omitted, both roles
    # use ai_openrouter_models. These are intentionally separate from the
    # Ollama model tags above: an Ollama tag must never be sent to OpenRouter.
    ai_routing_openrouter_models: str | None = None
    ai_customer_openrouter_models: str | None = None
    ai_routing_max_output_tokens: int = Field(default=192, ge=64, le=1024)
    ai_customer_max_output_tokens: int = Field(default=640, ge=128, le=2048)
    ai_api_key_secret_ref: str = "env:OPENROUTER_API_KEY"
    # First OpenAI-compatible endpoint. This is the complete chat-completions
    # URL so an operator can point it at either an IP address or a domain.
    # The model is deliberately independent from every later fallback.
    ai_primary_chat_completions_url: str = "http://192.168.40.43:4000/v1/chat/completions"
    # An OpenAI-compatible server still needs an explicit model ID in every
    # request. Operators can override this default with the server's exact
    # advertised ID, keeping audit records aligned with provider requests.
    ai_primary_model: str | None = "openai/gpt-5-nano"
    ai_primary_api_key_secret_ref: str = "env:PRIMARY_LLM_API_KEY"
    ai_primary_attempt_timeout_seconds: float = Field(default=45.0, gt=0, le=120)
    # GPT-5-compatible gateways can reject explicit temperature while reasoning
    # is active. Match the OpenAI-compatible default request shape unless an
    # operator explicitly enables this parameter for another server.
    ai_primary_send_temperature: bool = False
    ai_primary_response_format: Literal["json_schema", "json_object", "none"] = "json_object"
    # GPT-5 reasoning gateways count hidden reasoning against this budget.  A
    # 2,048-token cap can therefore end with ``finish_reason=length`` and no
    # JSON content for our moderately large decision schema.
    ai_primary_max_output_tokens: int = Field(default=8192, ge=128, le=8192)
    # A malformed completion is safe to retry because chat completion generation
    # has no external side effects. Keep this bounded before failover begins.
    ai_primary_malformed_response_retries: int = Field(default=1, ge=0, le=2)
    # A separate local/OpenAI-compatible fallback, attempted only after the
    # primary endpoint rejects, times out, or returns invalid structured output.
    ai_secondary_chat_completions_url: str = "http://127.0.0.1:8002/v1/chat/completions"
    # Use the same model ID by default so the required local second attempt is
    # active out of the box. Operators can select a model advertised by their
    # local server independently.
    ai_secondary_model: str | None = "openai/gpt-5-nano"
    # When omitted, the secondary endpoint reuses the primary credential. This
    # preserves existing deployments while allowing separate credentials.
    ai_secondary_api_key_secret_ref: str | None = None
    ai_secondary_attempt_timeout_seconds: float = Field(default=45.0, gt=0, le=120)
    ai_trust_env: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434"
    # Free-tier OpenRouter models may queue before generating. Keep each attempt bounded while
    # allowing enough time for a usable structured reply.
    ai_http_timeout_seconds: float = Field(default=120.0, gt=0, le=180)
    ai_openrouter_attempt_timeout_seconds: float = Field(default=90.0, gt=0, le=120)
    session_ttl_seconds: int = Field(default=43_200, ge=900, le=604_800)
    session_cookie_name: str = "ad_ops_session"
    csrf_cookie_name: str = "ad_ops_csrf"
    session_cookie_secure: bool = True
    inventory_hold_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    inbound_quiet_window_seconds: int = Field(default=12, ge=1, le=45)
    inbound_max_aggregation_seconds: int = Field(default=45, ge=1, le=45)
    response_max_attempts: int = Field(default=3, ge=1, le=10)
    response_retry_base_seconds: int = Field(default=5, ge=1, le=300)
    response_retry_cap_seconds: int = Field(default=300, ge=1, le=3600)
    # A failed connection proves Telegram did not accept the message, so a
    # bounded recovery window is safe after a transient egress outage.
    response_unavailable_recovery_max_attempts: int = Field(default=8, ge=1, le=20)
    response_unavailable_recovery_window_seconds: int = Field(default=3600, ge=60, le=86_400)
    response_unavailable_recovery_delay_seconds: int = Field(default=300, ge=30, le=3600)
    response_sending_timeout_seconds: int = Field(default=120, ge=30, le=900)
    receipt_max_bytes: int = Field(default=5_242_880, ge=1024, le=20_971_520)
    receipt_access_ttl_seconds: int = Field(default=300, ge=30, le=900)
    production_publishing_enabled: bool = False
    publication_max_attempts: int = Field(default=5, ge=1, le=20)
    publication_retry_base_seconds: int = Field(default=5, ge=1, le=300)
    publication_retry_cap_seconds: int = Field(default=300, ge=1, le=3600)

    readiness_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        if not url.startswith(("postgresql+psycopg://", "postgresql+asyncpg://")):
            raise ValueError("database_url must use an async PostgreSQL SQLAlchemy driver")
        return value

    @field_validator("rabbitmq_url")
    @classmethod
    def validate_rabbitmq_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("amqp://", "amqps://")):
            raise ValueError("rabbitmq_url must use amqp or amqps")
        return value

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("redis_url must use redis or rediss")
        return value

    @field_validator("s3_endpoint_url")
    @classmethod
    def validate_s3_endpoint(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("s3_endpoint_url must be an absolute HTTP(S) URL")
        return value.rstrip("/")

    @field_validator("telegram_http_proxy_url", mode="before")
    @classmethod
    def validate_telegram_proxy_url(cls, value: object) -> str | None:
        if value is None:
            return None
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw, str) or not raw.strip():
            return None
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("telegram_http_proxy_url must be an absolute HTTP(S) proxy URL")
        return raw.rstrip("/")

    @field_validator(
        "ollama_base_url",
        "public_api_base_url",
        "ai_primary_chat_completions_url",
        "ai_secondary_chat_completions_url",
    )
    @classmethod
    def validate_ollama_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("service base URLs must be absolute HTTP(S) URLs")
        return value.rstrip("/")

    @field_validator("ai_model", "ai_fallback_model", "ai_routing_model")
    @classmethod
    def validate_ai_model(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or len(normalized) > 160:
            raise ValueError("AI model must be between 1 and 160 characters")
        return normalized

    @field_validator("ai_primary_model", "ai_secondary_model", mode="before")
    @classmethod
    def validate_primary_ai_model(cls, value: object) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str):
            raise ValueError("AI primary model must be a string")
        normalized = value.strip()
        if len(normalized) > 160:
            raise ValueError("AI primary model must be between 1 and 160 characters")
        return normalized

    @field_validator("ai_openrouter_models")
    @classmethod
    def validate_openrouter_models(cls, value: str) -> str:
        return cls._normalize_openrouter_models(value)

    @field_validator("ai_routing_openrouter_models", "ai_customer_openrouter_models")
    @classmethod
    def validate_optional_openrouter_models(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return cls._normalize_openrouter_models(value)

    @staticmethod
    def _normalize_openrouter_models(value: str) -> str:
        models = tuple(part.strip() for part in value.split(",") if part.strip())
        if not models or len(models) > 10 or any(len(model) > 160 for model in models):
            raise ValueError("ai_openrouter_models must contain 1 to 10 model IDs")
        if len(set(models)) != len(models):
            raise ValueError("ai_openrouter_models must not contain duplicate model IDs")
        return ",".join(models)

    @property
    def openrouter_model_priority(self) -> tuple[str, ...]:
        """Validated OpenRouter model IDs in strict first-to-last attempt order."""

        return tuple(self.ai_openrouter_models.split(","))

    @property
    def routing_openrouter_model_priority(self) -> tuple[str, ...]:
        return self._role_openrouter_models(self.ai_routing_openrouter_models)

    @property
    def customer_openrouter_model_priority(self) -> tuple[str, ...]:
        return self._role_openrouter_models(self.ai_customer_openrouter_models)

    def _role_openrouter_models(self, configured: str | None) -> tuple[str, ...]:
        return tuple((configured or self.ai_openrouter_models).split(","))

    @property
    def customer_model(self) -> str:
        return self.ai_customer_model or self.ai_model

    @field_validator("s3_bucket")
    @classmethod
    def validate_s3_bucket(cls, value: str) -> str:
        if not 3 <= len(value) <= 63 or not all(
            character.islower() or character.isdigit() or character in {"-", "."}
            for character in value
        ):
            raise ValueError("s3_bucket must be a valid lowercase S3 bucket name")
        return value

    @field_validator("session_hmac_key", "audit_hash_key", "telegram_webhook_hmac_key")
    @classmethod
    def validate_hmac_key_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("HMAC keys must contain at least 32 bytes")
        return value

    @field_validator(
        "ai_api_key_secret_ref",
        "ai_primary_api_key_secret_ref",
        "ai_secondary_api_key_secret_ref",
        "telegram_polling_token_secret_ref",
        "telegram_polling_webhook_secret_ref",
    )
    @classmethod
    def validate_ai_secret_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name = value.removeprefix("env:")
        if not value.startswith("env:") or not name or not name.replace("_", "A").isalnum():
            raise ValueError("ai_api_key_secret_ref must use env:VARIABLE_NAME")
        if name.upper() != name:
            raise ValueError("ai_api_key_secret_ref variable name must be uppercase")
        return value

    @model_validator(mode="after")
    def reject_unsafe_production_values(self) -> Self:
        if self.ai_provider == "openai_compatible" and self.ai_primary_model is None:
            raise ValueError("ai_primary_model is required when ai_provider is openai_compatible")
        if self.inbound_quiet_window_seconds > self.inbound_max_aggregation_seconds:
            raise ValueError("quiet window cannot exceed maximum aggregation")
        if self.response_retry_base_seconds > self.response_retry_cap_seconds:
            raise ValueError("retry base cannot exceed retry cap")
        if self.response_unavailable_recovery_max_attempts < self.response_max_attempts:
            raise ValueError("unavailable recovery attempts cannot be below response max attempts")
        if self.publication_retry_base_seconds > self.publication_retry_cap_seconds:
            raise ValueError("publication retry base cannot exceed retry cap")
        if self.ai_openrouter_attempt_timeout_seconds > self.ai_http_timeout_seconds:
            raise ValueError("OpenRouter attempt timeout cannot exceed AI HTTP timeout")
        if self.ai_primary_attempt_timeout_seconds > self.ai_http_timeout_seconds:
            raise ValueError("primary AI attempt timeout cannot exceed AI HTTP timeout")
        if self.ai_secondary_attempt_timeout_seconds > self.ai_http_timeout_seconds:
            raise ValueError("secondary AI attempt timeout cannot exceed AI HTTP timeout")
        if self.environment != "production":
            return self
        if self.object_storage_backend != "s3":
            raise ValueError("production object storage must use the S3 backend")
        if self.telegram_polling_account_id is not None:
            raise ValueError("Telegram long polling is only available outside production")

        secrets = (
            self.database_url.get_secret_value(),
            self.rabbitmq_url.get_secret_value(),
            self.redis_url.get_secret_value(),
            self.s3_access_key.get_secret_value(),
            self.s3_secret_key.get_secret_value(),
            self.session_hmac_key.get_secret_value(),
            self.audit_hash_key.get_secret_value(),
            self.telegram_webhook_hmac_key.get_secret_value(),
        )
        if any("replace-with" in secret.lower() for secret in secrets):
            raise ValueError("placeholder credentials are forbidden in production")
        if not self.s3_endpoint_url.startswith("https://"):
            raise ValueError("production S3 endpoints must use HTTPS")
        database_query = parse_qs(urlparse(self.database_url.get_secret_value()).query)
        database_tls = database_query.get("sslmode", database_query.get("ssl", []))
        if database_tls != ["verify-full"]:
            raise ValueError("production PostgreSQL must use sslmode=verify-full")
        if self.task_backend == "rabbitmq" and not self.rabbitmq_url.get_secret_value().startswith(
            "amqps://"
        ):
            raise ValueError("production RabbitMQ must use AMQPS")
        if not self.redis_url.get_secret_value().startswith("rediss://"):
            raise ValueError("production Redis must use TLS")
        if not self.session_cookie_secure:
            raise ValueError("production session cookies must be secure")
        if not self.telegram_api_base_url.startswith("https://"):
            raise ValueError("production Telegram API endpoints must use HTTPS")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the process settings after one strict validation pass."""

    return Settings()
