# mypy: disable-error-code="no-untyped-def"
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.catalog.persistence import (
    AdvertisingPlanRecord,
    ChannelRecord,
    MessagingAccountRecord,
    PlanVersionRecord,
)
from ad_ops.domains.identity.persistence import UserRecord
from ad_ops.domains.inventory.persistence import (
    InventorySlotRecord,
    SlotHoldRecord,
    SlotReservationRecord,
)
from ad_ops.domains.orders.persistence import (
    CampaignRequirementRecord,
    ChannelApprovalRecord,
    OrderLineRecord,
    OrderRecord,
    QuotationLineRecord,
    QuotationRecord,
    ReceiptRecord,
)
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.domains.publishing.entities import (
    PlatformErrorKind,
    PlatformPublishError,
    PublicationCommand,
    PublicationState,
    PublishResult,
    ReconciliationResult,
)
from ad_ops.domains.publishing.persistence import (
    PublicationJobRecord,
    PublishingOutboxRecord,
    SqlAlchemyPublishingUnitOfWorkFactory,
)
from ad_ops.domains.publishing.service import PublicationConsumer
from ad_ops.infrastructure.database import Base, load_model_metadata
from ad_ops.shared.errors import ApplicationError

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def publishing_database() -> AsyncIterator[tuple[object, dict[str, object]]]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    schema = f"publishing_test_{uuid.uuid4().hex}"
    admin = create_async_engine(url)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        load_model_metadata()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        now = datetime(2026, 9, 7, 12, tzinfo=UTC)
        async with sessions() as session:
            organization = OrganizationRecord(
                slug=f"org-{uuid.uuid4().hex[:8]}", name="Synthetic", timezone="Asia/Tehran"
            )
            user = UserRecord(
                email=f"publisher-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Publisher",
                password_hash="synthetic",
            )
            session.add_all([organization, user])
            await session.flush()
            account = MessagingAccountRecord(organization_id=organization.id, name="Account")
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
            requirement = CampaignRequirementRecord(
                organization_id=organization.id,
                state="READY",
                requirements={"campaign": "synthetic"},
                created_by_user_id=user.id,
                created_at=now,
            )
            session.add(requirement)
            await session.flush()
            plans = [
                AdvertisingPlanRecord(
                    organization_id=organization.id,
                    channel_id=channel.id,
                    code=f"PLAN-{index}",
                )
                for index, channel in enumerate(channels, 1)
            ]
            session.add_all(plans)
            await session.flush()
            versions = [
                PlanVersionRecord(
                    organization_id=organization.id,
                    plan_id=plan.id,
                    version_number=1,
                    revision=1,
                    state="PUBLISHED",
                    name=f"Plan {index}",
                    price_minor_units=1000,
                    currency="IRR",
                    valid_from=now - timedelta(days=1),
                    published_at=now,
                )
                for index, plan in enumerate(plans, 1)
            ]
            session.add_all(versions)
            await session.flush()
            quote = QuotationRecord(
                organization_id=organization.id,
                requirement_id=requirement.id,
                state="ACCEPTED",
                currency="IRR",
                subtotal_minor_units=2000,
                discount_minor_units=0,
                total_minor_units=2000,
                expires_at=now + timedelta(days=2),
                version=1,
                created_by_user_id=user.id,
                created_at=now,
                accepted_at=now,
                idempotency_key="quote",
                request_hash="q" * 64,
            )
            session.add(quote)
            await session.flush()
            quote_lines = [
                QuotationLineRecord(
                    organization_id=organization.id,
                    quotation_id=quote.id,
                    plan_version_id=version.id,
                    channel_id=channel.id,
                    plan_name="Snapshot",
                    price_minor_units=1000,
                    discount_minor_units=0,
                    final_minor_units=1000,
                    currency="IRR",
                )
                for channel, version in zip(channels, versions, strict=True)
            ]
            session.add_all(quote_lines)
            await session.flush()
            order = OrderRecord(
                organization_id=organization.id,
                quotation_id=quote.id,
                state="APPROVED",
                currency="IRR",
                expected_minor_units=2000,
                version=3,
                created_by_user_id=user.id,
                created_at=now,
                updated_at=now,
                idempotency_key="order",
                request_hash="o" * 64,
            )
            session.add(order)
            await session.flush()
            session.add_all(
                [
                    OrderLineRecord(
                        organization_id=organization.id,
                        order_id=order.id,
                        quotation_line_id=line.id,
                        channel_id=channel.id,
                        plan_version_id=version.id,
                        price_minor_units=1000,
                        discount_minor_units=0,
                        final_minor_units=1000,
                        currency="IRR",
                    )
                    for line, channel, version in zip(quote_lines, channels, versions, strict=True)
                ]
            )
            receipt = ReceiptRecord(
                organization_id=organization.id,
                order_id=order.id,
                state="APPROVED",
                object_key="private/synthetic",
                content_type="image/png",
                size_bytes=10,
                sha256="a" * 64,
                uploaded_by_user_id=user.id,
                created_at=now,
                idempotency_key="receipt",
                request_hash="r" * 64,
            )
            approvals = [
                ChannelApprovalRecord(
                    organization_id=organization.id,
                    order_id=order.id,
                    channel_id=channel.id,
                    state="APPROVED",
                    reviewer_id=user.id,
                    decided_at=now,
                    reason="approved",
                )
                for channel in channels
            ]
            slot = InventorySlotRecord(
                organization_id=organization.id,
                channel_id=channels[0].id,
                starts_at=now + timedelta(minutes=1),
                ends_at=now + timedelta(hours=2),
                state="OPEN",
            )
            session.add_all([receipt, *approvals, slot])
            await session.flush()
            hold = SlotHoldRecord(
                organization_id=organization.id,
                slot_id=slot.id,
                holder_reference=order.id,
                state="CONVERTED",
                expires_at=now + timedelta(minutes=10),
                idempotency_key="hold",
                request_hash="h" * 64,
                converted_at=now,
            )
            session.add(hold)
            await session.flush()
            reservation = SlotReservationRecord(
                organization_id=organization.id,
                slot_id=slot.id,
                hold_id=hold.id,
                holder_reference=order.id,
                state="ACTIVE",
                idempotency_key="reservation",
                request_hash="s" * 64,
            )
            session.add(reservation)
            await session.commit()
            ids = {
                "organization": organization.id,
                "user": user.id,
                "order": order.id,
                "channels": tuple(channel.id for channel in channels),
                "approvals": tuple(approval.id for approval in approvals),
                "slot": slot.id,
                "reservation": reservation.id,
                "now": now,
            }
        yield SqlAlchemyPublishingUnitOfWorkFactory(sessions), ids
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def make_ready_job(factory, ids):
    now = ids["now"]
    async with factory() as uow:
        ad = await uow.create_advertisement(
            ids["organization"], ids["order"], ids["user"], now, "advertisement"
        )
        content = await uow.add_content_version(
            ids["organization"], ad.id, {"text": "approved"}, ids["user"], now, "content"
        )
        await uow.approve_content(ids["organization"], content.id, ids["user"], now)
        job = await uow.create_publication_job(
            ids["organization"],
            ad.id,
            ids["channels"][0],
            ids["reservation"],
            content.id,
            now + timedelta(minutes=5),
            ids["user"],
            now,
            3,
            False,
        )
        await uow.commit()
        return ad, content, job


@pytest.mark.asyncio
async def test_job_and_outbox_are_idempotent(publishing_database) -> None:
    factory, ids = publishing_database
    ad, content, first = await make_ready_job(factory, ids)
    async with factory() as uow:
        duplicate = await uow.create_publication_job(
            ids["organization"],
            ad.id,
            ids["channels"][0],
            ids["reservation"],
            content.id,
            ids["now"] + timedelta(minutes=5),
            ids["user"],
            ids["now"],
            3,
            False,
        )
        await uow.commit()
    async with factory() as uow:
        count = await uow.session.scalar(select(func.count()).select_from(PublishingOutboxRecord))
    assert duplicate.id == first.id
    assert count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_state", ["PENDING", "REJECTED"])
async def test_partial_or_revoked_approval_blocks_handoff(
    publishing_database, approval_state: str
) -> None:
    factory, ids = publishing_database
    async with factory() as uow:
        approval = await uow.session.get(ChannelApprovalRecord, ids["approvals"][1])
        assert approval is not None
        approval.state = approval_state
        await uow.commit()
    with pytest.raises(ApplicationError) as blocked:
        await make_ready_job(factory, ids)
    assert blocked.value.code == "APPROVALS_INCOMPLETE"


@pytest.mark.asyncio
async def test_revoked_approval_after_scheduling_blocks_consumer(publishing_database) -> None:
    factory, ids = publishing_database
    _, _, job = await make_ready_job(factory, ids)
    async with factory() as uow:
        approval = await uow.session.get(ChannelApprovalRecord, ids["approvals"][0])
        stored_job = await uow.session.get(PublicationJobRecord, job.id)
        assert approval is not None and stored_job is not None
        approval.state = "PENDING"
        stored_job.next_attempt_at = ids["now"] + timedelta(minutes=5)
        await uow.commit()
    async with factory() as uow:
        command = await uow.authorize_delivery(job.id, ids["now"] + timedelta(minutes=5))
        await uow.commit()
    async with factory() as uow:
        stored_job = await uow.session.get(PublicationJobRecord, job.id)
        assert stored_job is not None and stored_job.state == "DEAD_LETTER"
        assert stored_job.last_error_code == "APPROVALS_INCOMPLETE"
    assert command is None


@pytest.mark.asyncio
async def test_expired_booking_blocks_handoff(publishing_database) -> None:
    factory, ids = publishing_database
    async with factory() as uow:
        slot = await uow.session.get(InventorySlotRecord, ids["slot"])
        assert slot is not None
        slot.ends_at = ids["now"] + timedelta(minutes=2)
        await uow.commit()
    with pytest.raises(ApplicationError) as blocked:
        await make_ready_job(factory, ids)
    assert blocked.value.code == "BOOKING_EXPIRED"


class AlwaysTransientAdapter:
    async def publish(self, command: PublicationCommand) -> PublishResult:
        raise PlatformPublishError(PlatformErrorKind.TRANSIENT, "RATE_LIMITED", "retry")

    async def reconcile(self, command: PublicationCommand) -> ReconciliationResult:
        return ReconciliationResult(False)


@pytest.mark.asyncio
async def test_retry_exhaustion_is_visible_as_dead_letter(publishing_database) -> None:
    factory, ids = publishing_database
    _, _, job = await make_ready_job(factory, ids)
    current = ids["now"] + timedelta(minutes=5)
    consumer = PublicationConsumer(
        factory,
        AlwaysTransientAdapter(),
        retry_base_seconds=1,
        retry_cap_seconds=1,
        clock=lambda: current,
    )
    for _ in range(3):
        await consumer.consume(job.id)
        current += timedelta(seconds=1)
    async with factory() as uow:
        dead_letters = await uow.list_dead_letters(ids["organization"])
    assert len(dead_letters) == 1
    assert dead_letters[0].state is PublicationState.DEAD_LETTER
