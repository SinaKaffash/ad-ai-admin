import json
import logging

from ad_ops.infrastructure.logging import CORRELATION_ID, JsonFormatter, configure_logging


def test_structured_log_includes_correlation_id_and_redacts_secrets() -> None:
    token = CORRELATION_ID.set("request-123")
    try:
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="handled",
            args=(),
            exc_info=None,
        )
        record.fields = {
            "token": "do-not-log",
            "component": "api",
            "nested": {"s3_secret_key": "also-do-not-log"},
        }
        payload = json.loads(JsonFormatter().format(record))
    finally:
        CORRELATION_ID.reset(token)

    assert payload["correlation_id"] == "request-123"
    assert payload["fields"] == {
        "token": "[REDACTED]",
        "component": "api",
        "nested": {"s3_secret_key": "[REDACTED]"},
    }


def test_telegram_bot_tokens_are_redacted_from_log_messages() -> None:
    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=(
            "HTTP Request: POST https://api.telegram.org/"
            "bot123456789:superSecretTokenValue/getUpdates"
        ),
        args=(),
        exc_info=None,
    )

    payload = json.loads(JsonFormatter().format(record))

    assert payload["message"].endswith("/bot[REDACTED]/getUpdates")
    assert "superSecretTokenValue" not in payload["message"]


def test_http_client_request_logs_are_suppressed() -> None:
    configure_logging("INFO")

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
