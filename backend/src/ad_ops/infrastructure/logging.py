"""Structured JSON logging with correlation context and conservative redaction."""

import contextvars
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

CORRELATION_ID = contextvars.ContextVar[str]("correlation_id", default="unassigned")
_SECRET_KEY_MARKERS = ("authorization", "cookie", "credential", "password", "secret", "token")
_TELEGRAM_TOKEN_IN_URL = re.compile(r"/bot\d+:[A-Za-z0-9_-]+/")


def _is_secret_key(key: str) -> bool:
    normalized = key.lower()
    return normalized in {"database_url", "rabbitmq_url"} or any(
        marker in normalized for marker in _SECRET_KEY_MARKERS
    )


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _is_secret_key(key) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact(item) for item in value]
    return value


def _redact_message(message: str) -> str:
    return _TELEGRAM_TOKEN_IN_URL.sub("/bot[REDACTED]/", message)


class JsonFormatter(logging.Formatter):
    """Emit one machine-readable JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact_message(record.getMessage()),
            "correlation_id": CORRELATION_ID.get(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload["fields"] = _redact(fields)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
