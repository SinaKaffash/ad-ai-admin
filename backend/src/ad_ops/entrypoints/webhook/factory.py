from dataclasses import dataclass

from fastapi import FastAPI

from ad_ops.domains.conversations.persistence import SqlAlchemyConversationUnitOfWorkFactory
from ad_ops.domains.conversations.service import WebhookService
from ad_ops.domains.identity.security import HmacTokenProtector
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.entrypoints.webhook.router import router
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter


@dataclass(frozen=True, slots=True)
class WebhookServices:
    telegram: WebhookService


def create_webhook_app(
    *,
    settings: Settings | None = None,
    readiness: ReadinessService | None = None,
    webhook_services: WebhookServices | None = None,
) -> FastAPI:
    app = create_http_app("webhook", settings=settings, readiness=readiness)
    resources = app.state.dependencies
    if webhook_services is None:
        if resources is None:
            raise ValueError("webhook_services are required when resources are overridden")
        resolved = app.state.settings
        webhook_services = WebhookServices(
            WebhookService(
                SqlAlchemyConversationUnitOfWorkFactory(
                    resources.session_factory,
                    quiet_window_seconds=resolved.inbound_quiet_window_seconds,
                    max_aggregation_seconds=resolved.inbound_max_aggregation_seconds,
                    response_max_attempts=resolved.response_max_attempts,
                ),
                TelegramBusinessAdapter(
                    api_base_url=resolved.telegram_api_base_url,
                    timeout_seconds=resolved.telegram_http_timeout_seconds,
                ),
                HmacTokenProtector(resolved.telegram_webhook_hmac_key.get_secret_value()),
                max_payload_bytes=resolved.telegram_webhook_max_bytes,
            )
        )
    app.state.webhook_services = webhook_services
    app.include_router(router)
    return app
