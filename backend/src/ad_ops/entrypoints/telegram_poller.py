"""Bridge Telegram long polling into the authenticated local webhook process."""

import asyncio
import json
import logging
import random
from contextlib import suppress
from typing import Any
from uuid import uuid4

import httpx

from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings
from ad_ops.infrastructure.logging import CORRELATION_ID, configure_logging
from ad_ops.infrastructure.secrets import EnvironmentSecretResolver

logger = logging.getLogger(__name__)
ALLOWED_UPDATES = [
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
]


def _failure_fields(exc: Exception, stage: str, failures: int) -> dict[str, Any]:
    # Never log exception text, request URLs or response bodies: they can contain secrets.
    ceiling = min(60.0, 3.0 * 2 ** min(failures - 1, 5))
    delay = random.uniform(ceiling / 2, ceiling)
    code = "invalid_response"
    hint = "Check the response format and application logs."
    status = None
    if isinstance(exc, httpx.TransportError):
        code = "network_unavailable"
        hint = (
            "Check Telegram connectivity, DNS, TLS and HTTPS_PROXY/ALL_PROXY settings."
            if stage == "get_updates"
            else "Check that the local webhook is listening on 127.0.0.1:8001."
        )
    elif isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        code = "http_error"
        if status in {401, 403, 404, 409}:
            delay = 60.0
            code = "configuration_error"
            hint = (
                "Check the bot token; ensure only one poller and no remote webhook are active."
                if stage == "get_updates"
                else "Check the local account ID and webhook secret configuration."
            )
        elif status == 429:
            code = "rate_limited"
            hint = "Waiting before retrying the rate-limited request."
            with suppress(ValueError, TypeError, AttributeError):
                retry_after = exc.response.json().get("parameters", {}).get("retry_after")
                if type(retry_after) is int and retry_after > 0:
                    delay = max(delay, float(retry_after))
            with suppress(ValueError):
                retry_header = float(exc.response.headers.get("Retry-After", "0"))
                if 0 < retry_header < float("inf"):
                    delay = max(delay, retry_header)
    return {
        "stage": stage,
        "error_type": type(exc).__name__,
        "error_code": code,
        "status_code": status,
        "consecutive_failures": failures,
        "retry_in_seconds": delay,
        "hint": hint,
    }


async def serve() -> None:
    settings = get_settings()
    account_id = settings.telegram_polling_account_id
    if account_id is None:
        raise RuntimeError("AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID is required")
    secrets = EnvironmentSecretResolver()
    token = secrets.resolve(settings.telegram_polling_token_secret_ref)
    webhook_secret = secrets.resolve(settings.telegram_polling_webhook_secret_ref)
    telegram_url = f"{settings.telegram_api_base_url.rstrip('/')}/bot{token}/getUpdates"
    local_url = f"http://127.0.0.1:8001/webhooks/telegram/{account_id}"
    offset: int | None = None
    timeout = httpx.Timeout(
        settings.telegram_http_timeout_seconds,
        read=max(30.0, settings.telegram_http_timeout_seconds + 25.0),
    )
    failures = 0

    logger.info("telegram local poller started", extra={"fields": {"account_id": str(account_id)}})
    async with (
        httpx.AsyncClient(timeout=timeout, trust_env=settings.telegram_polling_trust_env) as client,
        httpx.AsyncClient(
            timeout=settings.telegram_http_timeout_seconds, trust_env=False
        ) as local_client,
    ):
        while True:
            correlation = CORRELATION_ID.set(str(uuid4()))
            stage = "get_updates"
            try:
                response = await client.post(
                    telegram_url,
                    json={
                        "offset": offset,
                        "timeout": 20,
                        "allowed_updates": ALLOWED_UPDATES,
                    },
                )
                response.raise_for_status()
                payload = response.json()
                if (
                    not isinstance(payload, dict)
                    or payload.get("ok") is not True
                    or not isinstance(payload.get("result"), list)
                ):
                    raise ValueError("Telegram returned an invalid polling response")
                # Validate the entire batch before acknowledging any of it.
                previous_id = -1
                for update in payload["result"]:
                    if (
                        not isinstance(update, dict)
                        or type(update.get("update_id")) is not int
                        or update["update_id"] <= previous_id
                    ):
                        raise ValueError("Telegram returned invalid update IDs")
                    previous_id = update["update_id"]
                stage = "deliver_webhook"
                for update in payload["result"]:
                    update_id = update["update_id"]
                    if offset is not None and update_id < offset:
                        continue
                    delivery = await local_client.post(
                        local_url,
                        content=json.dumps(update, separators=(",", ":")),
                        headers={
                            "Content-Type": "application/json",
                            "X-Telegram-Bot-Api-Secret-Token": webhook_secret,
                            "X-Correlation-ID": CORRELATION_ID.get(),
                        },
                    )
                    # Authentication/configuration failures must not acknowledge and
                    # discard updates. Retry after the webhook has been repaired.
                    delivery.raise_for_status()
                    offset = update_id + 1
                if failures:
                    logger.info(
                        "telegram polling recovered",
                        extra={"fields": {"account_id": str(account_id), "failures": failures}},
                    )
                failures = 0
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                failures += 1
                fields = _failure_fields(exc, stage, failures)
                fields["account_id"] = str(account_id)
                logger.warning(
                    "telegram polling iteration failed",
                    extra={"fields": fields},
                )
                # This is the dedicated polling process, never a task worker.
                await asyncio.sleep(fields["retry_in_seconds"])
            finally:
                CORRELATION_ID.reset(correlation)


def main() -> None:
    configure_asyncio_for_psycopg()
    settings = get_settings()
    configure_logging(settings.log_level)
    with suppress(KeyboardInterrupt):
        asyncio.run(serve())


if __name__ == "__main__":
    main()
