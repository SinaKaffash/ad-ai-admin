from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

import pytest

from ad_ops.domains.publishing.service import PublishingService
from ad_ops.shared.errors import ApplicationError
from tests.fakes import principal


class DeniedUow:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    async def has_permission(self, principal, permission, channel_id=None) -> bool:
        return False


class DeniedFactory:
    def __call__(self) -> DeniedUow:
        return DeniedUow()


@pytest.mark.asyncio
async def test_schedule_requires_publishing_permission() -> None:
    service = PublishingService(DeniedFactory())  # type: ignore[arg-type]

    with pytest.raises(ApplicationError) as denied:
        await service.schedule(
            principal(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            datetime(2026, 9, 8, tzinfo=UTC),
        )

    assert denied.value.code == "PERMISSION_DENIED"


@pytest.mark.asyncio
async def test_schedule_rejects_naive_timestamp_before_repository_access() -> None:
    service = PublishingService(DeniedFactory())  # type: ignore[arg-type]

    with pytest.raises(ApplicationError) as invalid:
        await service.schedule(
            principal(), uuid4(), uuid4(), uuid4(), uuid4(), datetime(2026, 9, 8)
        )

    assert invalid.value.code == "SCHEDULE_TIME_INVALID"
