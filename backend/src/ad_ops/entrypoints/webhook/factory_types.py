from typing import Protocol

from ad_ops.domains.conversations.service import WebhookService


class WebhookServicesProtocol(Protocol):
    telegram: WebhookService
