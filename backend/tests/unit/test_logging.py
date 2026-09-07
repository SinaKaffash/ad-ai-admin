import json
import logging

from ad_ops.infrastructure.logging import CORRELATION_ID, JsonFormatter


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
