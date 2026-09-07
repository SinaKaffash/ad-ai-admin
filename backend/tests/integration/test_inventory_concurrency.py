# mypy: disable-error-code="no-untyped-def,no-any-return"
import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.catalog.persistence import ChannelRecord, MessagingAccountRecord
from ad_ops.domains.inventory.entities import HoldView
from ad_ops.domains.inventory.persistence import (
    InventorySlotRecord,
    SqlAlchemyInventoryUnitOfWorkFactory,
)
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, load_model_metadata
from ad_ops.shared.errors import ApplicationError

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def postgres_inventory() -> AsyncIterator[
    tuple[SqlAlchemyInventoryUnitOfWorkFactory, uuid.UUID, uuid.UUID]
]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    schema = f"inventory_test_{uuid.uuid4().hex}"
    admin = create_async_engine(url)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        load_model_metadata()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = SqlAlchemyInventoryUnitOfWorkFactory(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        async with factory() as uow:
            organization = OrganizationRecord(
                slug=f"org-{uuid.uuid4().hex[:10]}", name="Synthetic", timezone="Asia/Tehran"
            )
            uow.session.add(organization)
            await uow.session.flush()
            account = MessagingAccountRecord(organization_id=organization.id, name="Synthetic")
            uow.session.add(account)
            await uow.session.flush()
            channel = ChannelRecord(
                organization_id=organization.id, account_id=account.id, name="Synthetic"
            )
            uow.session.add(channel)
            await uow.session.flush()
            slot = InventorySlotRecord(
                organization_id=organization.id,
                channel_id=channel.id,
                starts_at=datetime(2026, 2, 1, tzinfo=UTC),
                ends_at=datetime(2026, 2, 2, tzinfo=UTC),
            )
            uow.session.add(slot)
            await uow.commit()
            organization_id, slot_id = organization.id, slot.id
        yield factory, organization_id, slot_id
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_only_one_of_two_concurrent_conflicting_holds_succeeds(postgres_inventory) -> None:
    factory, organization_id, slot_id = postgres_inventory
    now = datetime(2026, 1, 1, tzinfo=UTC)
    gate = asyncio.Event()

    async def contender(index: int) -> HoldView:
        async with factory() as uow:
            await gate.wait()
            result = await uow.create_hold(
                organization_id,
                slot_id,
                uuid.uuid4(),
                f"hold-{index}",
                f"hash-{index}",
                now,
                now + timedelta(minutes=15),
            )
            await uow.commit()
            return result

    tasks = [asyncio.create_task(contender(index)) for index in range(2)]
    gate.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert sum(isinstance(result, HoldView) for result in results) == 1
    failures = [result for result in results if isinstance(result, ApplicationError)]
    assert len(failures) == 1
    assert failures[0].code == "SLOT_UNAVAILABLE"


@pytest.mark.asyncio
async def test_repository_idempotency_and_expired_hold_replacement(postgres_inventory) -> None:
    factory, organization_id, slot_id = postgres_inventory
    now = datetime(2026, 1, 1, tzinfo=UTC)
    holder = uuid.uuid4()
    async with factory() as uow:
        first = await uow.create_hold(
            organization_id,
            slot_id,
            holder,
            "same-key",
            "same-hash",
            now,
            now + timedelta(seconds=1),
        )
        await uow.commit()
    async with factory() as uow:
        duplicate = await uow.create_hold(
            organization_id,
            slot_id,
            holder,
            "same-key",
            "same-hash",
            now,
            now + timedelta(seconds=1),
        )
        await uow.commit()
    assert duplicate.id == first.id
    async with factory() as uow:
        with pytest.raises(ApplicationError) as reused:
            await uow.create_hold(
                organization_id,
                slot_id,
                uuid.uuid4(),
                "same-key",
                "different-hash",
                now,
                now + timedelta(seconds=1),
            )
    assert reused.value.code == "IDEMPOTENCY_KEY_REUSED"
    async with factory() as uow:
        released = await uow.release_hold(organization_id, first.id, now + timedelta(seconds=2))
        await uow.commit()
    async with factory() as uow:
        released_retry = await uow.release_hold(
            organization_id, first.id, now + timedelta(seconds=3)
        )
        await uow.commit()
    assert released.state.value == "EXPIRED"
    assert released_retry.state.value == "EXPIRED"
    async with factory() as uow:
        replacement = await uow.create_hold(
            organization_id,
            slot_id,
            uuid.uuid4(),
            "new-key",
            "new-hash",
            now + timedelta(seconds=2),
            now + timedelta(minutes=10),
        )
        await uow.commit()
    assert replacement.id != first.id
    async with factory() as uow:
        reservation = await uow.reserve(
            organization_id, replacement.id, "reserve-1", "reserve-hash", now + timedelta(seconds=3)
        )
        await uow.commit()
    async with factory() as uow:
        duplicate_reservation = await uow.reserve(
            organization_id,
            replacement.id,
            "reserve-retry",
            "retry-hash",
            now + timedelta(seconds=4),
        )
        await uow.commit()
    assert duplicate_reservation.id == reservation.id
