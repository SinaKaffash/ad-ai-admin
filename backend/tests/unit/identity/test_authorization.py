from uuid import uuid4

import pytest

from ad_ops.domains.identity.permissions import Permission, ResourceType
from ad_ops.domains.identity.service import (
    AuditQueryService,
    AuthorizationService,
    IdentityAdministrationService,
)
from ad_ops.shared.errors import ApplicationError
from tests.fakes import FakePasswordVerifier, FakeUnitOfWork, principal


@pytest.mark.asyncio
async def test_cross_tenant_permission_is_denied() -> None:
    uow = FakeUnitOfWork()
    actor = principal()
    other_organization = uuid4()
    uow.permissions.add(
        (other_organization, actor.user_id, Permission.ORGANIZATION_READ, None, None)
    )

    with pytest.raises(ApplicationError) as captured:
        await AuthorizationService(lambda: uow).require(actor, Permission.ORGANIZATION_READ)

    assert captured.value.code == "PERMISSION_DENIED"


@pytest.mark.asyncio
async def test_missing_permission_is_denied() -> None:
    uow = FakeUnitOfWork()
    actor = principal()

    with pytest.raises(ApplicationError) as captured:
        await AuthorizationService(lambda: uow).require(actor, Permission.AUDIT_READ)

    assert captured.value.status_code == 403


@pytest.mark.asyncio
async def test_channel_scoped_permission_only_matches_its_resource() -> None:
    uow = FakeUnitOfWork()
    actor = principal()
    assigned_channel = uuid4()
    other_channel = uuid4()
    uow.permissions.add(
        (
            actor.organization_id,
            actor.user_id,
            Permission.CHANNEL_MANAGE,
            ResourceType.CHANNEL,
            assigned_channel,
        )
    )
    authorization = AuthorizationService(lambda: uow)

    await authorization.require(
        actor,
        Permission.CHANNEL_MANAGE,
        resource_type=ResourceType.CHANNEL,
        resource_id=assigned_channel,
    )
    with pytest.raises(ApplicationError):
        await authorization.require(
            actor,
            Permission.CHANNEL_MANAGE,
            resource_type=ResourceType.CHANNEL,
            resource_id=other_channel,
        )
    with pytest.raises(ApplicationError):
        await authorization.require(actor, Permission.CHANNEL_MANAGE)


@pytest.mark.asyncio
async def test_role_grant_uses_principal_tenant_and_is_audited() -> None:
    uow = FakeUnitOfWork()
    actor = principal()
    target_user = uuid4()
    uow.users.add(target_user)
    uow.permissions.add(
        (
            actor.organization_id,
            actor.user_id,
            Permission.IDENTITY_ROLE_ASSIGN,
            None,
            None,
        )
    )
    service = IdentityAdministrationService(lambda: uow, FakePasswordVerifier())

    grant = await service.grant_role(
        actor,
        user_id=target_user,
        role_code="AUDITOR",
        resource_type=None,
        resource_id=None,
        correlation_id="grant-1",
    )

    assert grant.user_id == target_user
    assert uow.events[-1].organization_id == actor.organization_id
    assert uow.events[-1].event_type == "IDENTITY_ROLE_GRANTED"
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_sensitive_audit_read_is_permission_checked_and_audited() -> None:
    uow = FakeUnitOfWork()
    actor = principal()
    service = AuditQueryService(lambda: uow)

    with pytest.raises(ApplicationError) as denied:
        await service.list_events(actor, limit=25, before=None, correlation_id="audit-denied")
    assert denied.value.code == "PERMISSION_DENIED"
    assert uow.events == []

    uow.permissions.add((actor.organization_id, actor.user_id, Permission.AUDIT_READ, None, None))
    assert (
        await service.list_events(actor, limit=25, before=None, correlation_id="audit-success")
        == ()
    )
    assert uow.events[-1].event_type == "AUDIT_EVENTS_VIEWED"
    assert uow.events[-1].organization_id == actor.organization_id
    assert uow.commits == 1
