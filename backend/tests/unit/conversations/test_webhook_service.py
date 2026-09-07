from datetime import UTC, datetime
from pathlib import Path
from typing import Self
from uuid import uuid4

import pytest

from ad_ops.domains.conversations.entities import IngestResult
from ad_ops.domains.conversations.service import WebhookService
from ad_ops.domains.identity.security import HmacTokenProtector
from ad_ops.infrastructure.telegram import TelegramBusinessAdapter
from ad_ops.shared.errors import ApplicationError

FIXTURES = Path(__file__).parents[2] / "fixtures" / "telegram"


class FakeUow:
    def __init__(self, digest: str | None) -> None:
        self.digest = digest
        self.seen = []
        self.commits = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def webhook_secret_digest(self, account_id):
        return self.digest

    async def ingest(self, account_id, update, metadata):
        duplicate = any(item.update_id == update.update_id for item in self.seen)
        if not duplicate:
            self.seen.append(update)
        return IngestResult(uuid4(), duplicate, update.kind)

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_new_then_duplicate_fixture_is_idempotent() -> None:
    protector = HmacTokenProtector("a-test-key-that-is-longer-than-32-bytes")
    uow = FakeUow(protector.digest("expected_secret"))
    service = WebhookService(
        lambda: uow,
        TelegramBusinessAdapter(),
        protector,
        max_payload_bytes=10000,
        clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
    )
    body = (FIXTURES / "new_message.json").read_bytes()

    first = await service.receive(uuid4(), "expected_secret", body)
    second = await service.receive(uuid4(), "expected_secret", body)

    assert first.duplicate is False
    assert second.duplicate is True
    assert len(uow.seen) == 1


@pytest.mark.asyncio
async def test_unauthorized_event_is_rejected_before_validation() -> None:
    protector = HmacTokenProtector("a-test-key-that-is-longer-than-32-bytes")
    uow = FakeUow(protector.digest("expected_secret"))
    service = WebhookService(
        lambda: uow, TelegramBusinessAdapter(), protector, max_payload_bytes=10000
    )
    with pytest.raises(ApplicationError) as caught:
        await service.receive(uuid4(), "wrong_secret", b"not-json and must not be parsed")
    assert caught.value.code == "TELEGRAM_WEBHOOK_UNAUTHORIZED"
    assert not uow.seen


@pytest.mark.asyncio
async def test_malformed_authorized_event_is_rejected() -> None:
    protector = HmacTokenProtector("a-test-key-that-is-longer-than-32-bytes")
    uow = FakeUow(protector.digest("expected_secret"))
    service = WebhookService(
        lambda: uow, TelegramBusinessAdapter(), protector, max_payload_bytes=10000
    )
    with pytest.raises(ApplicationError) as caught:
        await service.receive(
            uuid4(), "expected_secret", (FIXTURES / "malformed.json").read_bytes()
        )
    assert caught.value.code == "TELEGRAM_WEBHOOK_INVALID"
