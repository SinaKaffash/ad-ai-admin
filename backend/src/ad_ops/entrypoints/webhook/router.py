from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel

from ad_ops.entrypoints.http_app import read_bounded_body
from ad_ops.entrypoints.webhook.factory_types import WebhookServicesProtocol
from ad_ops.shared.errors import ApplicationError

router = APIRouter(prefix="/webhooks/telegram", tags=["telegram-webhook"])


class WebhookResponse(BaseModel):
    accepted: bool = True
    duplicate: bool
    event_type: str


@router.post("/{account_id}", response_model=WebhookResponse)
async def telegram_webhook(
    account_id: UUID,
    request: Request,
    secret: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> WebhookResponse:
    services = cast(WebhookServicesProtocol, request.app.state.webhook_services)
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError:
            declared_size = 0
        if declared_size > request.app.state.settings.telegram_webhook_max_bytes:
            raise ApplicationError(
                "TELEGRAM_WEBHOOK_TOO_LARGE", "The webhook payload is too large.", 413
            )
    body = await read_bounded_body(
        request,
        request.app.state.settings.telegram_webhook_max_bytes,
        "TELEGRAM_WEBHOOK_TOO_LARGE",
    )
    result = await services.telegram.receive(account_id, secret, body)
    return WebhookResponse(duplicate=result.duplicate, event_type=result.kind.value)
