# mypy: disable-error-code="no-untyped-def"

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.catalog.packages import PackageService
from ad_ops.domains.catalog.persistence import ChannelRecord, MessagingAccountRecord
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
    RoleRecord,
    UserRecord,
)
from ad_ops.domains.inventory.persistence import InventorySlotRecord
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, load_model_metadata
from ad_ops.shared.errors import ApplicationError

pytestmark = pytest.mark.integration


def principal(organization_id: uuid.UUID, user_id: uuid.UUID) -> Principal:
    return Principal(
        session_id=uuid.uuid4(),
        organization_id=organization_id,
        organization_slug="test",
        organization_name="Test",
        user_id=user_id,
        email=f"{user_id}@example.test",
        display_name="Tester",
        csrf_token_hash="synthetic",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def package_database() -> AsyncIterator[tuple[PackageService, dict[str, object]]]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    schema = f"package_test_{uuid.uuid4().hex}"
    admin = create_async_engine(url)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        load_model_metadata()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            organization = OrganizationRecord(slug=f"org-{uuid.uuid4().hex[:8]}", name="Test")
            other_organization = OrganizationRecord(
                slug=f"other-{uuid.uuid4().hex[:8]}", name="Other"
            )
            owner = UserRecord(
                email=f"owner-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Owner",
                password_hash="synthetic",
            )
            scoped = UserRecord(
                email=f"scoped-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Scoped",
                password_hash="synthetic",
            )
            outsider = UserRecord(
                email=f"outsider-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Outsider",
                password_hash="synthetic",
            )
            role = RoleRecord(
                code=f"PACKAGE_{uuid.uuid4().hex[:8]}",
                name="Package",
                description="Synthetic",
                is_system=False,
            )
            session.add_all([organization, other_organization, owner, scoped, outsider, role])
            await session.flush()
            permissions = [
                PermissionRecord(code=code, description=code)
                for code in ("catalog.read", "catalog.manage", "inventory.read")
            ]
            session.add_all(permissions)
            await session.flush()
            session.add_all(
                [
                    RolePermissionRecord(role_id=role.id, permission_id=item.id)
                    for item in permissions
                ]
            )
            session.add(
                RoleAssignmentRecord(
                    organization_id=organization.id,
                    user_id=owner.id,
                    role_id=role.id,
                    assigned_by_user_id=owner.id,
                )
            )
            account = MessagingAccountRecord(organization_id=organization.id, name="Telegram")
            session.add(account)
            await session.flush()
            channels = [
                ChannelRecord(
                    organization_id=organization.id,
                    account_id=account.id,
                    name=f"Channel {index}",
                )
                for index in (1, 2)
            ]
            session.add_all(channels)
            await session.flush()
            session.add(
                ResourceAssignmentRecord(
                    organization_id=organization.id,
                    user_id=scoped.id,
                    role_id=role.id,
                    resource_type="CHANNEL",
                    resource_id=channels[0].id,
                    assigned_by_user_id=owner.id,
                )
            )
            starts_at = datetime.now(UTC) + timedelta(days=1)
            for channel in channels:
                session.add(
                    InventorySlotRecord(
                        organization_id=organization.id,
                        channel_id=channel.id,
                        starts_at=starts_at,
                        ends_at=starts_at + timedelta(hours=1),
                    )
                )
            await session.commit()
            ids = {
                "organization": organization.id,
                "other_organization": other_organization.id,
                "owner": owner.id,
                "scoped": scoped.id,
                "outsider": outsider.id,
                "account": account.id,
                "channels": tuple(channel.id for channel in channels),
                "starts_at": starts_at,
            }
        yield PackageService(sessions), ids
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_package_commands_scope_idempotency_and_common_availability(package_database) -> None:
    service, ids = package_database
    owner = principal(ids["organization"], ids["owner"])
    created = await service.create(
        owner,
        ids["account"],
        "پکیج مشهد",
        ["مشهد"],
        list(ids["channels"]),
        "create-package",
    )
    duplicate = await service.create(
        owner,
        ids["account"],
        "پکیج مشهد",
        ["مشهد"],
        list(ids["channels"]),
        "create-package",
    )
    assert duplicate["id"] == created["id"]

    start = ids["starts_at"] - timedelta(hours=1)
    availability = await service.availability(
        owner, uuid.UUID(created["id"]), start, start + timedelta(hours=3)
    )
    assert len(availability["channels"]) == 2
    assert len(availability["common_slots"]) == 1

    scoped = principal(ids["organization"], ids["scoped"])
    assert await service.list_packages(scoped) == {"items": []}
    with pytest.raises(ApplicationError) as denied:
        await service.get(scoped, uuid.UUID(created["id"]))
    assert denied.value.code == "PERMISSION_DENIED"

    outsider = principal(ids["other_organization"], ids["outsider"])
    with pytest.raises(ApplicationError) as missing:
        await service.get(outsider, uuid.UUID(created["id"]))
    assert missing.value.code == "PACKAGE_NOT_FOUND"


@pytest.mark.asyncio
async def test_package_revision_and_membership_validation(package_database) -> None:
    service, ids = package_database
    owner = principal(ids["organization"], ids["owner"])
    created = await service.create(
        owner, ids["account"], "پکیج", [], list(ids["channels"]), "create"
    )
    package_id = uuid.UUID(created["id"])
    with pytest.raises(ApplicationError) as duplicate_members:
        await service.update(
            owner,
            package_id,
            "پکیج",
            [],
            [ids["channels"][0], ids["channels"][0]],
            created["revision"],
            False,
            "bad-members",
        )
    assert duplicate_members.value.code == "INVALID_PACKAGE_MEMBERS"

    with pytest.raises(ApplicationError) as revision:
        await service.update(
            owner,
            package_id,
            "پکیج جدید",
            [],
            list(ids["channels"]),
            99,
            False,
            "bad-revision",
        )
    assert revision.value.code == "REVISION_CONFLICT"
