from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

import pytest

from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.orders.entities import ReviewDecision
from ad_ops.domains.orders.service import CommercialService
from ad_ops.shared.errors import ApplicationError
from tests.fakes import principal


class DeniedApprovalUow:
    def __init__(self) -> None:
        self.channel_id = uuid4()
        self.decided = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def approval_channel(self, organization_id, approval_id):
        return self.channel_id

    async def has_permission(self, organization_id, user_id, permission, channel_id=None) -> bool:
        assert permission is Permission.APPROVAL_REVIEW
        assert channel_id == self.channel_id
        return False

    async def decide_approval(self, *args, **kwargs):
        self.decided = True


class UnusedStorage:
    async def store(self, **kwargs):
        raise AssertionError("storage must not be called")

    async def access(self, object_key, now):
        raise AssertionError("storage must not be called")


@pytest.mark.asyncio
async def test_unauthorized_manager_cannot_decide_channel_approval() -> None:
    uow = DeniedApprovalUow()
    service = CommercialService(
        lambda: uow,
        UnusedStorage(),
        clock=lambda: datetime(2026, 9, 7, tzinfo=UTC),
    )

    with pytest.raises(ApplicationError) as caught:
        await service.decide_approval(
            principal(), uuid4(), ReviewDecision.APPROVED, "synthetic review"
        )

    assert caught.value.code == "PERMISSION_DENIED"
    assert uow.decided is False
