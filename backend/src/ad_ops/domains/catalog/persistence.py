# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment"
import uuid
from datetime import UTC, datetime
from typing import Self

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    exists,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.content_persistence import PlanSupersessionRecord
from ad_ops.domains.catalog.entities import (
    AccountView,
    ChannelView,
    Constraint,
    DraftData,
    LifecycleState,
    PlanHistory,
    PlanVersionState,
    PlanVersionView,
    Rule,
    RuleOperator,
)
from ad_ops.domains.catalog.rules import ensure_editable, require_revision
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RoleAssignmentRecord,
    RolePermissionRecord,
)
from ad_ops.infrastructure.database import Base, SessionFactory
from ad_ops.shared.errors import ApplicationError


class MessagingAccountRecord(Base):
    __tablename__ = "messaging_accounts"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_accounts_state"),
        CheckConstraint("platform = 'TELEGRAM_BUSINESS'", name="ck_accounts_platform"),
        CheckConstraint(
            "autonomous_rollout_percentage BETWEEN 0 AND 100",
            name="ck_accounts_autonomy_rollout",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="TELEGRAM_BUSINESS")
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    bot_token_secret_ref: Mapped[str | None] = mapped_column(String(255))
    webhook_secret_digest: Mapped[str | None] = mapped_column(String(64))
    autonomous_messaging_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)
    autonomous_rollout_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChannelRecord(Base):
    __tablename__ = "channels"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("id", "organization_id", "account_id"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_channels_org_account", "organization_id", "account_id"),
        CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_channels_state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    catalog_source_id: Mapped[str | None] = mapped_column(String(64))
    telegram_username: Mapped[str | None] = mapped_column(String(64))
    public_url: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(160))
    subscribers: Mapped[int | None] = mapped_column(BigInteger)
    average_views: Mapped[int | None] = mapped_column(BigInteger)
    source_page: Mapped[int | None] = mapped_column(Integer)
    catalog_imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PackageRecord(Base):
    """A deliberate, tenant-owned grouping of channels sold together."""

    __tablename__ = "channel_packages"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("id", "organization_id", "account_id"),
        UniqueConstraint("organization_id", "account_id", "normalized_name"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_package_state"),
        Index("ix_packages_org_account", "organization_id", "account_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(160), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PackageAliasRecord(Base):
    __tablename__ = "channel_package_aliases"
    __table_args__ = (
        UniqueConstraint("organization_id", "account_id", "normalized_alias"),
        ForeignKeyConstraint(
            ["package_id", "organization_id", "account_id"],
            [
                "channel_packages.id",
                "channel_packages.organization_id",
                "channel_packages.account_id",
            ],
            ondelete="CASCADE",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    alias: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(160), nullable=False)


class PackageMemberRecord(Base):
    __tablename__ = "channel_package_members"
    __table_args__ = (
        UniqueConstraint("package_id", "channel_id"),
        UniqueConstraint("package_id", "position"),
        ForeignKeyConstraint(
            ["package_id", "organization_id", "account_id"],
            [
                "channel_packages.id",
                "channel_packages.organization_id",
                "channel_packages.account_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["channel_id", "organization_id", "account_id"],
            ["channels.id", "channels.organization_id", "channels.account_id"],
            ondelete="RESTRICT",
        ),
    )
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)


class AdvertisingPlanRecord(Base):
    __tablename__ = "advertising_plans"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("organization_id", "channel_id", "code"),
        ForeignKeyConstraint(
            ["channel_id", "organization_id"],
            ["channels.id", "channels.organization_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("state IN ('ACTIVE', 'RETIRED')", name="ck_plans_state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlanVersionRecord(Base):
    __tablename__ = "advertising_plan_versions"
    __table_args__ = (
        UniqueConstraint("id", "organization_id"),
        UniqueConstraint("plan_id", "version_number"),
        Index(
            "uq_plan_one_draft", "plan_id", unique=True, postgresql_where=text("state = 'DRAFT'")
        ),
        CheckConstraint("price_minor_units >= 0", name="ck_plan_version_price_nonnegative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_plan_version_currency"),
        CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name="ck_plan_version_validity"
        ),
        CheckConstraint("state IN ('DRAFT', 'PUBLISHED')", name="ck_plan_version_state"),
        ForeignKeyConstraint(
            ["plan_id", "organization_id"],
            ["advertising_plans.id", "advertising_plans.organization_id"],
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2000))
    price_minor_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_regular_price_minor_units: Mapped[int | None] = mapped_column(BigInteger)
    source_festival_price_minor_units: Mapped[int | None] = mapped_column(BigInteger)


class CatalogImportRecord(Base):
    __tablename__ = "catalog_imports"
    __table_args__ = (
        UniqueConstraint("organization_id", "account_id", "source_digest"),
        ForeignKeyConstraint(
            ["account_id", "organization_id"],
            ["messaging_accounts.id", "messaging_accounts.organization_id"],
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_count: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_count: Mapped[int] = mapped_column(Integer, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EligibilityRuleRecord(Base):
    __tablename__ = "plan_eligibility_rules"
    __table_args__ = (
        UniqueConstraint("plan_version_id", "key"),
        CheckConstraint(
            "operator IN ('EQUALS', 'IN', 'GTE', 'LTE')", name="ck_eligibility_operator"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("advertising_plan_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    operator: Mapped[str] = mapped_column(String(16), nullable=False)


class EligibilityRuleValueRecord(Base):
    __tablename__ = "plan_eligibility_rule_values"
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("plan_eligibility_rules.id", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[str] = mapped_column(String(500), nullable=False)


class ContentConstraintRecord(Base):
    __tablename__ = "plan_content_constraints"
    __table_args__ = (UniqueConstraint("plan_version_id", "key"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("advertising_plan_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[str] = mapped_column(String(500), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32))


class SqlAlchemyCatalogUnitOfWork:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._factory()
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._session is not None:
            if self._session.in_transaction():
                await self._session.rollback()
            await self._session.close()
            self._session = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("Unit of work has not been entered")
        return self._session

    async def commit(self) -> None:
        await self.session.commit()

    async def has_permission(
        self,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        permission: Permission,
        channel_id: uuid.UUID | None = None,
    ) -> bool:
        org = exists(
            select(RoleAssignmentRecord.id)
            .join(
                RolePermissionRecord, RolePermissionRecord.role_id == RoleAssignmentRecord.role_id
            )
            .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
            .where(
                RoleAssignmentRecord.organization_id == organization_id,
                RoleAssignmentRecord.user_id == user_id,
                RoleAssignmentRecord.revoked_at.is_(None),
                PermissionRecord.code == permission.value,
            )
        )
        condition = org
        if channel_id is not None:
            scoped = exists(
                select(ResourceAssignmentRecord.id)
                .join(
                    RolePermissionRecord,
                    RolePermissionRecord.role_id == ResourceAssignmentRecord.role_id,
                )
                .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
                .where(
                    ResourceAssignmentRecord.organization_id == organization_id,
                    ResourceAssignmentRecord.user_id == user_id,
                    ResourceAssignmentRecord.resource_type == "CHANNEL",
                    ResourceAssignmentRecord.resource_id == channel_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                    PermissionRecord.code == permission.value,
                )
            )
            condition = or_(org, scoped)
        return bool(await self.session.scalar(select(condition)))

    async def create_account(self, organization_id: uuid.UUID, name: str) -> AccountView:
        if not name:
            raise ApplicationError("INVALID_ACCOUNT_NAME", "Account name must not be blank.", 422)
        row = MessagingAccountRecord(organization_id=organization_id, name=name)
        self.session.add(row)
        await self.session.flush()
        return self._account(row)

    async def create_channel(
        self, organization_id: uuid.UUID, account_id: uuid.UUID, name: str
    ) -> ChannelView:
        if not name:
            raise ApplicationError("INVALID_CHANNEL_NAME", "Channel name must not be blank.", 422)
        account = await self.session.scalar(
            select(MessagingAccountRecord).where(
                MessagingAccountRecord.id == account_id,
                MessagingAccountRecord.organization_id == organization_id,
                MessagingAccountRecord.state == "ACTIVE",
            )
        )
        if account is None:
            raise ApplicationError("ACCOUNT_NOT_FOUND", "Account was not found.", 404)
        row = ChannelRecord(organization_id=organization_id, account_id=account_id, name=name)
        self.session.add(row)
        await self.session.flush()
        return self._channel(row)

    async def update_channel(
        self,
        organization_id: uuid.UUID,
        channel_id: uuid.UUID,
        name: str | None,
        retire: bool,
        expected_revision: int,
    ) -> ChannelView:
        row = await self._channel_locked(organization_id, channel_id)
        require_revision(row.revision, expected_revision)
        if row.state == "RETIRED":
            raise ApplicationError("CHANNEL_RETIRED", "The channel is retired.", 409)
        if name is not None:
            if not name:
                raise ApplicationError(
                    "INVALID_CHANNEL_NAME", "Channel name must not be blank.", 422
                )
            row.name = name
        if retire:
            row.state = "RETIRED"
            row.retired_at = datetime.now(UTC)
        row.revision += 1
        await self.session.flush()
        return self._channel(row)

    async def create_plan(
        self, organization_id: uuid.UUID, channel_id: uuid.UUID, code: str, data: DraftData
    ) -> PlanVersionView:
        channel = await self.session.scalar(
            select(ChannelRecord).where(
                ChannelRecord.id == channel_id,
                ChannelRecord.organization_id == organization_id,
                ChannelRecord.state == "ACTIVE",
            )
        )
        if channel is None:
            raise ApplicationError("CHANNEL_NOT_FOUND", "Channel was not found.", 404)
        if not code:
            raise ApplicationError("INVALID_PLAN_CODE", "Plan code must not be blank.", 422)
        duplicate = await self.session.scalar(
            select(
                exists().where(
                    AdvertisingPlanRecord.organization_id == organization_id,
                    AdvertisingPlanRecord.channel_id == channel_id,
                    AdvertisingPlanRecord.code == code,
                )
            )
        )
        if duplicate:
            raise ApplicationError("PLAN_CODE_EXISTS", "A plan with this code already exists.", 409)
        plan = AdvertisingPlanRecord(
            organization_id=organization_id, channel_id=channel_id, code=code
        )
        self.session.add(plan)
        await self.session.flush()
        version = self._new_version(plan, 1, data)
        self.session.add(version)
        await self.session.flush()
        await self._replace_children(version.id, data)
        return await self._view(plan, version)

    async def channel_for_plan(self, organization_id: uuid.UUID, plan_id: uuid.UUID) -> uuid.UUID:
        value = await self.session.scalar(
            select(AdvertisingPlanRecord.channel_id).where(
                AdvertisingPlanRecord.id == plan_id,
                AdvertisingPlanRecord.organization_id == organization_id,
            )
        )
        if value is None:
            raise ApplicationError("PLAN_NOT_FOUND", "Plan was not found.", 404)
        return value

    async def channel_for_version(
        self, organization_id: uuid.UUID, version_id: uuid.UUID
    ) -> uuid.UUID:
        value = await self.session.scalar(
            select(AdvertisingPlanRecord.channel_id)
            .join(PlanVersionRecord, PlanVersionRecord.plan_id == AdvertisingPlanRecord.id)
            .where(
                PlanVersionRecord.id == version_id,
                PlanVersionRecord.organization_id == organization_id,
            )
        )
        if value is None:
            raise ApplicationError("PLAN_VERSION_NOT_FOUND", "Plan version was not found.", 404)
        return value

    async def create_draft_version(
        self, organization_id: uuid.UUID, plan_id: uuid.UUID, expected_plan_revision: int
    ) -> PlanVersionView:
        plan = await self._plan_locked(organization_id, plan_id)
        require_revision(plan.revision, expected_plan_revision)
        if plan.state == "RETIRED":
            raise ApplicationError("PLAN_RETIRED", "The plan is retired.", 409)
        if await self.session.scalar(
            select(
                exists().where(
                    PlanVersionRecord.plan_id == plan_id, PlanVersionRecord.state == "DRAFT"
                )
            )
        ):
            raise ApplicationError("DRAFT_ALREADY_EXISTS", "This plan already has a draft.", 409)
        latest = await self.session.scalar(
            select(PlanVersionRecord)
            .where(PlanVersionRecord.plan_id == plan_id)
            .order_by(PlanVersionRecord.version_number.desc())
            .limit(1)
        )
        if latest is None:
            raise ApplicationError("PLAN_NOT_FOUND", "Plan was not found.", 404)
        data = (await self._view(plan, latest)).data
        version = self._new_version(plan, latest.version_number + 1, data)
        self.session.add(version)
        plan.revision += 1
        await self.session.flush()
        await self._replace_children(version.id, data)
        return await self._view(plan, version)

    async def update_draft(
        self,
        organization_id: uuid.UUID,
        version_id: uuid.UUID,
        expected_revision: int,
        data: DraftData,
    ) -> PlanVersionView:
        version, plan = await self._version_locked(organization_id, version_id)
        ensure_editable(PlanVersionState(version.state))
        require_revision(version.revision, expected_revision)
        for key, value in (
            ("name", data.name),
            ("description", data.description),
            ("price_minor_units", data.price_minor_units),
            ("currency", data.currency),
            ("valid_from", data.valid_from),
            ("valid_to", data.valid_to),
        ):
            setattr(version, key, value)
        version.revision += 1
        await self._replace_children(version.id, data)
        await self.session.flush()
        return await self._view(plan, version)

    async def publish(
        self, organization_id: uuid.UUID, version_id: uuid.UUID, expected_revision: int
    ) -> PlanVersionView:
        version, plan = await self._version_locked(organization_id, version_id, lock_plan=True)
        if plan.state == "RETIRED":
            raise ApplicationError("PLAN_RETIRED", "The plan is retired.", 409)
        ensure_editable(PlanVersionState(version.state))
        require_revision(version.revision, expected_revision)
        overlap = await self.session.scalar(
            select(
                exists().where(
                    PlanVersionRecord.plan_id == plan.id,
                    PlanVersionRecord.state == "PUBLISHED",
                    ~exists().where(
                        PlanSupersessionRecord.version_id == PlanVersionRecord.id,
                        PlanSupersessionRecord.effective_at <= version.valid_from,
                    ),
                    PlanVersionRecord.valid_from
                    < (
                        version.valid_to
                        if version.valid_to is not None
                        else datetime.max.replace(tzinfo=UTC)
                    ),
                    or_(
                        PlanVersionRecord.valid_to.is_(None),
                        PlanVersionRecord.valid_to > version.valid_from,
                    ),
                )
            )
        )
        if overlap:
            raise ApplicationError(
                "VALIDITY_OVERLAP", "Published version validity periods cannot overlap.", 409
            )
        version.state = "PUBLISHED"
        version.published_at = datetime.now(UTC)
        await self.session.flush()
        return await self._view(plan, version)

    async def retire_plan(
        self, organization_id: uuid.UUID, plan_id: uuid.UUID, expected_revision: int
    ) -> PlanHistory:
        plan = await self._plan_locked(organization_id, plan_id)
        require_revision(plan.revision, expected_revision)
        if plan.state == "RETIRED":
            raise ApplicationError("PLAN_RETIRED", "The plan is retired.", 409)
        plan.state = "RETIRED"
        plan.retired_at = datetime.now(UTC)
        plan.revision += 1
        await self.session.flush()
        return await self.history(organization_id, plan_id)

    async def current(
        self, organization_id: uuid.UUID, channel_id: uuid.UUID, at: datetime
    ) -> tuple[PlanVersionView, ...]:
        rows = (
            await self.session.execute(
                select(AdvertisingPlanRecord, PlanVersionRecord)
                .join(PlanVersionRecord, PlanVersionRecord.plan_id == AdvertisingPlanRecord.id)
                .join(ChannelRecord, ChannelRecord.id == AdvertisingPlanRecord.channel_id)
                .where(
                    AdvertisingPlanRecord.organization_id == organization_id,
                    AdvertisingPlanRecord.channel_id == channel_id,
                    PlanVersionRecord.state == "PUBLISHED",
                    ~exists().where(
                        PlanSupersessionRecord.version_id == PlanVersionRecord.id,
                        PlanSupersessionRecord.effective_at <= at,
                    ),
                    PlanVersionRecord.valid_from <= at,
                    or_(PlanVersionRecord.valid_to.is_(None), PlanVersionRecord.valid_to > at),
                    or_(
                        AdvertisingPlanRecord.retired_at.is_(None),
                        AdvertisingPlanRecord.retired_at > at,
                    ),
                    or_(ChannelRecord.retired_at.is_(None), ChannelRecord.retired_at > at),
                )
                .order_by(AdvertisingPlanRecord.code)
            )
        ).all()
        return tuple([await self._view(plan, version) for plan, version in rows])

    async def history(self, organization_id: uuid.UUID, plan_id: uuid.UUID) -> PlanHistory:
        plan = await self.session.scalar(
            select(AdvertisingPlanRecord).where(
                AdvertisingPlanRecord.id == plan_id,
                AdvertisingPlanRecord.organization_id == organization_id,
            )
        )
        if plan is None:
            raise ApplicationError("PLAN_NOT_FOUND", "Plan was not found.", 404)
        versions = (
            await self.session.scalars(
                select(PlanVersionRecord)
                .where(PlanVersionRecord.plan_id == plan.id)
                .order_by(PlanVersionRecord.version_number)
            )
        ).all()
        return PlanHistory(
            plan.id,
            plan.channel_id,
            plan.code,
            LifecycleState(plan.state),
            plan.revision,
            tuple([await self._view(plan, item) for item in versions]),
        )

    async def append_audit(self, event: AuditEvent) -> None:
        values = dict(
            organization_id=event.organization_id,
            actor_user_id=event.actor_user_id,
            event_type=event.event_type,
            outcome=event.outcome,
            target_type=event.target_type,
            target_id=event.target_id,
            correlation_id=event.correlation_id,
            identifier_hash=event.identifier_hash,
            details=event.details,
        )
        if event.occurred_at is not None:
            values["occurred_at"] = event.occurred_at
        self.session.add(AuditEventRecord(**values))

    async def _channel_locked(self, organization_id, channel_id):
        row = await self.session.scalar(
            select(ChannelRecord)
            .where(ChannelRecord.id == channel_id, ChannelRecord.organization_id == organization_id)
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("CHANNEL_NOT_FOUND", "Channel was not found.", 404)
        return row

    async def _plan_locked(self, organization_id, plan_id):
        row = await self.session.scalar(
            select(AdvertisingPlanRecord)
            .where(
                AdvertisingPlanRecord.id == plan_id,
                AdvertisingPlanRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("PLAN_NOT_FOUND", "Plan was not found.", 404)
        return row

    async def _version_locked(self, organization_id, version_id, lock_plan=False):
        version = await self.session.scalar(
            select(PlanVersionRecord)
            .where(
                PlanVersionRecord.id == version_id,
                PlanVersionRecord.organization_id == organization_id,
            )
            .with_for_update()
        )
        if version is None:
            raise ApplicationError("PLAN_VERSION_NOT_FOUND", "Plan version was not found.", 404)
        plan = (
            await self._plan_locked(organization_id, version.plan_id)
            if lock_plan
            else await self.session.get(AdvertisingPlanRecord, version.plan_id)
        )
        assert plan is not None
        return version, plan

    def _new_version(self, plan, number, data):
        return PlanVersionRecord(
            organization_id=plan.organization_id,
            plan_id=plan.id,
            version_number=number,
            name=data.name,
            description=data.description,
            price_minor_units=data.price_minor_units,
            currency=data.currency,
            valid_from=data.valid_from,
            valid_to=data.valid_to,
        )

    async def _replace_children(self, version_id, data):
        old_rules = (
            await self.session.scalars(
                select(EligibilityRuleRecord).where(
                    EligibilityRuleRecord.plan_version_id == version_id
                )
            )
        ).all()
        for row in old_rules:
            await self.session.delete(row)
        old_constraints = (
            await self.session.scalars(
                select(ContentConstraintRecord).where(
                    ContentConstraintRecord.plan_version_id == version_id
                )
            )
        ).all()
        for row in old_constraints:
            await self.session.delete(row)
        await self.session.flush()
        for rule in data.eligibility_rules:
            row = EligibilityRuleRecord(
                plan_version_id=version_id, key=rule.key, operator=rule.operator.value
            )
            self.session.add(row)
            await self.session.flush()
            self.session.add_all(
                [
                    EligibilityRuleValueRecord(rule_id=row.id, position=i, value=value)
                    for i, value in enumerate(rule.values)
                ]
            )
        self.session.add_all(
            [
                ContentConstraintRecord(
                    plan_version_id=version_id, key=item.key, value=item.value, unit=item.unit
                )
                for item in data.content_constraints
            ]
        )

    async def _view(self, plan, version):
        rules = (
            await self.session.scalars(
                select(EligibilityRuleRecord)
                .where(EligibilityRuleRecord.plan_version_id == version.id)
                .order_by(EligibilityRuleRecord.key)
            )
        ).all()
        rule_views = []
        for rule in rules:
            values = (
                await self.session.scalars(
                    select(EligibilityRuleValueRecord.value)
                    .where(EligibilityRuleValueRecord.rule_id == rule.id)
                    .order_by(EligibilityRuleValueRecord.position)
                )
            ).all()
            rule_views.append(Rule(rule.key, RuleOperator(rule.operator), tuple(values)))
        constraints = (
            await self.session.scalars(
                select(ContentConstraintRecord)
                .where(ContentConstraintRecord.plan_version_id == version.id)
                .order_by(ContentConstraintRecord.key)
            )
        ).all()
        data = DraftData(
            version.name,
            version.description,
            version.price_minor_units,
            version.currency,
            version.valid_from,
            version.valid_to,
            tuple(rule_views),
            tuple(Constraint(x.key, x.value, x.unit) for x in constraints),
        )
        return PlanVersionView(
            version.id,
            plan.id,
            plan.channel_id,
            plan.code,
            version.version_number,
            version.revision,
            PlanVersionState(version.state),
            data,
            version.published_at,
        )

    def _account(self, row):
        return AccountView(row.id, row.name, row.platform, LifecycleState(row.state), row.revision)

    def _channel(self, row):
        return ChannelView(
            row.id, row.account_id, row.name, LifecycleState(row.state), row.revision
        )


class SqlAlchemyCatalogUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemyCatalogUnitOfWork:
        return SqlAlchemyCatalogUnitOfWork(self._session_factory)
