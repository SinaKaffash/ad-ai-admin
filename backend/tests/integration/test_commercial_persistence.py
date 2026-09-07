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
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
    RoleRecord,
    UserRecord,
)
from ad_ops.domains.orders.entities import OrderState, ReviewDecision, StoredReceipt
from ad_ops.domains.orders.persistence import (
    NotificationOutboxRecord,
    OrderRecord,
    QuotationLineRecord,
    SqlAlchemyCommercialUnitOfWorkFactory,
)
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, load_model_metadata
from ad_ops.shared.errors import ApplicationError

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def commercial_database() -> AsyncIterator[
    tuple[SqlAlchemyCommercialUnitOfWorkFactory, dict[str, object]]
]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    schema = f"commercial_test_{uuid.uuid4().hex}"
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
            organization = OrganizationRecord(
                slug=f"org-{uuid.uuid4().hex[:8]}", name="Synthetic", timezone="Asia/Tehran"
            )
            reviewer = UserRecord(
                email=f"reviewer-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Reviewer",
                password_hash="synthetic",
            )
            outsider = UserRecord(
                email=f"outsider-{uuid.uuid4().hex[:8]}@example.test",
                display_name="Outsider",
                password_hash="synthetic",
            )
            role = RoleRecord(
                code=f"COMM_{uuid.uuid4().hex[:8]}",
                name="Commercial",
                description="Synthetic",
                is_system=False,
            )
            session.add_all([organization, reviewer, outsider, role])
            await session.flush()
            permissions = [
                PermissionRecord(code=code, description=code)
                for code in ("approval.read", "approval.review")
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
                    user_id=reviewer.id,
                    role_id=role.id,
                    assigned_by_user_id=reviewer.id,
                )
            )
            account = MessagingAccountRecord(organization_id=organization.id, name="Account")
            session.add(account)
            await session.flush()
            channels = [
                ChannelRecord(
                    organization_id=organization.id, account_id=account.id, name=f"Channel {index}"
                )
                for index in (1, 2)
            ]
            session.add_all(channels)
            await session.flush()
            plans = [
                AdvertisingPlanRecord(
                    organization_id=organization.id, channel_id=channel.id, code=f"PLAN-{index}"
                )
                for index, channel in enumerate(channels)
            ]
            session.add_all(plans)
            await session.flush()
            now = datetime(2026, 9, 7, tzinfo=UTC)
            versions = [
                PlanVersionRecord(
                    organization_id=organization.id,
                    plan_id=plan.id,
                    version_number=1,
                    revision=1,
                    state="PUBLISHED",
                    name=f"Snapshot {index}",
                    price_minor_units=1000 * index,
                    currency="IRR",
                    valid_from=now - timedelta(days=1),
                    published_at=now - timedelta(days=1),
                )
                for index, plan in enumerate(plans, 1)
            ]
            session.add_all(versions)
            await session.commit()
            ids = {
                "organization": organization.id,
                "reviewer": reviewer.id,
                "outsider": outsider.id,
                "versions": tuple(item.id for item in versions),
                "now": now,
            }
        yield SqlAlchemyCommercialUnitOfWorkFactory(sessions), ids
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_full_workflow_snapshots_rejects_receipt_and_approves_channels_independently(
    commercial_database,
) -> None:
    factory, ids = commercial_database
    org, reviewer, outsider, now = ids["organization"], ids["reviewer"], ids["outsider"], ids["now"]
    async with factory() as uow:
        requirement = await uow.create_requirement(
            org,
            None,
            {"campaign": "synthetic"},
            reviewer,
            now,
            "requirement-key",
            "requirement-hash",
        )
        duplicate_requirement = await uow.create_requirement(
            org,
            None,
            {"campaign": "synthetic"},
            reviewer,
            now,
            "requirement-key",
            "requirement-hash",
        )
        assert duplicate_requirement.id == requirement.id
        discount = await uow.request_discount(
            org,
            requirement.id,
            300,
            "IRR",
            "requested",
            reviewer,
            now,
            "discount-key",
            "discount-hash",
        )
        duplicate = await uow.request_discount(
            org,
            requirement.id,
            300,
            "IRR",
            "requested",
            reviewer,
            now,
            "discount-key",
            "discount-hash",
        )
        assert discount.state.value == "PENDING" and duplicate.id == discount.id
        discount = await uow.review_discount(
            org, discount.id, ReviewDecision.APPROVED, "authorized", reviewer, now
        )
        quote = await uow.create_quotation(
            org,
            requirement.id,
            ids["versions"],
            discount.id,
            now + timedelta(days=1),
            reviewer,
            now,
            "quote-key",
            "quote-hash",
        )
        order = await uow.create_order(org, quote.id, reviewer, now, "order-key", "order-hash")
        retried_order = await uow.create_order(
            org, quote.id, reviewer, now, "order-key", "order-hash"
        )
        assert retried_order.id == order.id
        first_receipt = await uow.attach_receipt(
            org,
            order.id,
            StoredReceipt("private/one", "image/png", 10, "a" * 64),
            reviewer,
            now,
            "receipt-one",
            "receipt-hash-one",
        )
        assert first_receipt.state.value == "AWAITING_REVIEW"
        rejected = await uow.review_receipt(
            org, first_receipt.id, ReviewDecision.REJECTED, "amount unclear", reviewer, 2500, now
        )
        assert rejected.state.value == "REJECTED"
        assert rejected.expected_minor_units == 2700
        assert rejected.observed_minor_units == 2500
        assert rejected.decision_reason == "amount unclear"
        second_receipt = await uow.attach_receipt(
            org,
            order.id,
            StoredReceipt("private/two", "application/pdf", 20, "b" * 64),
            reviewer,
            now,
            "receipt-two",
            "receipt-hash-two",
        )
        await uow.review_receipt(
            org, second_receipt.id, ReviewDecision.APPROVED, "matched manually", reviewer, 2700, now
        )
        approvals = await uow.list_approvals(org, reviewer)
        with pytest.raises(ApplicationError) as unauthorized:
            await uow.decide_approval(
                org, approvals[0].id, ReviewDecision.APPROVED, "unauthorized", outsider, now
            )
        assert unauthorized.value.code == "PERMISSION_DENIED"
        await uow.decide_approval(
            org, approvals[0].id, ReviewDecision.APPROVED, "channel one", reviewer, now
        )
        partial = await uow.session.get(OrderRecord, order.id)
        assert partial is not None and partial.state == OrderState.PARTIALLY_APPROVED.value
        with pytest.raises(ApplicationError) as duplicate_decision:
            await uow.decide_approval(
                org, approvals[0].id, ReviewDecision.APPROVED, "again", reviewer, now
            )
        assert duplicate_decision.value.code == "APPROVAL_ALREADY_DECIDED"
        await uow.decide_approval(
            org, approvals[1].id, ReviewDecision.APPROVED, "channel two", reviewer, now
        )
        await uow.commit()
    async with factory() as uow:
        lines = (await uow.session.scalars(select(QuotationLineRecord))).all()
        final = await uow.session.get(OrderRecord, order.id)
        outbox_count = await uow.session.scalar(
            select(func.count()).select_from(NotificationOutboxRecord)
        )
        assert sorted((line.price_minor_units, line.currency) for line in lines) == [
            (1000, "IRR"),
            (2000, "IRR"),
        ]
        assert sum(line.discount_minor_units for line in lines) == 300
        assert final is not None and final.state == OrderState.APPROVED.value
        assert outbox_count and outbox_count >= 10


@pytest.mark.asyncio
async def test_expired_quotation_is_rejected(commercial_database) -> None:
    factory, ids = commercial_database
    async with factory() as uow:
        requirement = await uow.create_requirement(
            ids["organization"], None, {"campaign": "stale"}, ids["reviewer"], ids["now"]
        )
        quote = await uow.create_quotation(
            ids["organization"],
            requirement.id,
            ids["versions"],
            None,
            ids["now"] + timedelta(seconds=1),
            ids["reviewer"],
            ids["now"],
            "stale-quote",
            "stale-hash",
        )
        with pytest.raises(ApplicationError) as stale:
            await uow.create_order(
                ids["organization"],
                quote.id,
                ids["reviewer"],
                ids["now"] + timedelta(seconds=2),
                "stale-order",
                "stale-order-hash",
            )
        assert stale.value.code == "QUOTATION_EXPIRED"
