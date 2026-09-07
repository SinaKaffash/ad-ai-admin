"""PostgreSQL models and repository adapter for identity and access control."""

import uuid
from datetime import datetime
from typing import Self

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    exists,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from ad_ops.domains.audit.entities import AuditEvent, AuditEventView
from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.identity.entities import LoginIdentity, RoleGrant, RoleView, SessionIdentity
from ad_ops.domains.identity.permissions import Permission, ResourceType
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.infrastructure.database import Base, SessionFactory


class UserRecord(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RoleRecord(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    is_system: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PermissionRecord(Base):
    __tablename__ = "permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RolePermissionRecord(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class RoleAssignmentRecord(Base):
    __tablename__ = "role_assignments"
    __table_args__ = (
        Index(
            "uq_role_assignments_active",
            "organization_id",
            "user_id",
            "role_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_role_assignments_org_user", "organization_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResourceAssignmentRecord(Base):
    __tablename__ = "resource_assignments"
    __table_args__ = (
        CheckConstraint("resource_type = 'CHANNEL'", name="ck_resource_assignments_type"),
        Index(
            "uq_resource_assignments_active",
            "organization_id",
            "user_id",
            "role_id",
            "resource_type",
            "resource_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index(
            "ix_resource_assignments_lookup",
            "organization_id",
            "user_id",
            "resource_type",
            "resource_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False
    )
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SessionRecord(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        Index("ix_sessions_org_user", "organization_id", "user_id"),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(80))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    user_agent_hash: Mapped[str | None] = mapped_column(String(64))


class SqlAlchemySecurityUnitOfWork:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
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

    async def get_login_identity(self, organization_slug: str, email: str) -> LoginIdentity | None:
        membership = or_(
            exists(
                select(RoleAssignmentRecord.id).where(
                    RoleAssignmentRecord.organization_id == OrganizationRecord.id,
                    RoleAssignmentRecord.user_id == UserRecord.id,
                    RoleAssignmentRecord.revoked_at.is_(None),
                )
            ),
            exists(
                select(ResourceAssignmentRecord.id).where(
                    ResourceAssignmentRecord.organization_id == OrganizationRecord.id,
                    ResourceAssignmentRecord.user_id == UserRecord.id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                )
            ),
        )
        row = (
            await self.session.execute(
                select(UserRecord, OrganizationRecord).where(
                    OrganizationRecord.slug == organization_slug,
                    UserRecord.email == email,
                    membership,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        user, organization = row
        return LoginIdentity(
            organization_id=organization.id,
            organization_slug=organization.slug,
            organization_name=organization.name,
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            password_hash=user.password_hash,
            user_disabled_at=user.disabled_at,
            organization_disabled_at=organization.disabled_at,
        )

    async def create_session(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        token_hash: str,
        csrf_token_hash: str,
        expires_at: datetime,
        ip_hash: str | None,
        user_agent_hash: str | None,
    ) -> uuid.UUID:
        record = SessionRecord(
            organization_id=organization_id,
            user_id=user_id,
            token_hash=token_hash,
            csrf_token_hash=csrf_token_hash,
            expires_at=expires_at,
            ip_hash=ip_hash,
            user_agent_hash=user_agent_hash,
        )
        self.session.add(record)
        await self.session.flush()
        return record.id

    async def get_session_identity(self, token_hash: str) -> SessionIdentity | None:
        row = (
            await self.session.execute(
                select(SessionRecord, UserRecord, OrganizationRecord)
                .join(UserRecord, UserRecord.id == SessionRecord.user_id)
                .join(OrganizationRecord, OrganizationRecord.id == SessionRecord.organization_id)
                .where(SessionRecord.token_hash == token_hash)
            )
        ).one_or_none()
        if row is None:
            return None
        session, user, organization = row
        return SessionIdentity(
            session_id=session.id,
            organization_id=organization.id,
            organization_slug=organization.slug,
            organization_name=organization.name,
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            csrf_token_hash=session.csrf_token_hash,
            expires_at=session.expires_at,
            revoked_at=session.revoked_at,
            user_disabled_at=user.disabled_at,
            organization_disabled_at=organization.disabled_at,
        )

    async def revoke_session(self, session_id: uuid.UUID, reason: str) -> bool:
        result = await self.session.execute(
            update(SessionRecord)
            .where(SessionRecord.id == session_id, SessionRecord.revoked_at.is_(None))
            .values(revoked_at=func.now(), revocation_reason=reason)
        )
        return bool(result.rowcount)

    async def has_permission(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        permission: Permission,
        resource_type: ResourceType | None = None,
        resource_id: uuid.UUID | None = None,
    ) -> bool:
        organization_grant = exists(
            select(RoleAssignmentRecord.id)
            .join(
                RolePermissionRecord, RolePermissionRecord.role_id == RoleAssignmentRecord.role_id
            )
            .join(
                PermissionRecord,
                PermissionRecord.id == RolePermissionRecord.permission_id,
            )
            .where(
                RoleAssignmentRecord.organization_id == organization_id,
                RoleAssignmentRecord.user_id == user_id,
                RoleAssignmentRecord.revoked_at.is_(None),
                PermissionRecord.code == permission.value,
            )
        )
        condition: ColumnElement[bool] = organization_grant
        if resource_type is not None and resource_id is not None:
            resource_grant = exists(
                select(ResourceAssignmentRecord.id)
                .join(
                    RolePermissionRecord,
                    RolePermissionRecord.role_id == ResourceAssignmentRecord.role_id,
                )
                .join(
                    PermissionRecord,
                    PermissionRecord.id == RolePermissionRecord.permission_id,
                )
                .where(
                    ResourceAssignmentRecord.organization_id == organization_id,
                    ResourceAssignmentRecord.user_id == user_id,
                    ResourceAssignmentRecord.resource_type == resource_type.value,
                    ResourceAssignmentRecord.resource_id == resource_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                    PermissionRecord.code == permission.value,
                )
            )
            condition = or_(organization_grant, resource_grant)
        return bool(await self.session.scalar(select(condition)))

    async def list_roles(self) -> tuple[RoleView, ...]:
        roles = (await self.session.scalars(select(RoleRecord).order_by(RoleRecord.code))).all()
        result: list[RoleView] = []
        for role in roles:
            permissions = (
                await self.session.scalars(
                    select(PermissionRecord.code)
                    .join(
                        RolePermissionRecord,
                        RolePermissionRecord.permission_id == PermissionRecord.id,
                    )
                    .where(RolePermissionRecord.role_id == role.id)
                    .order_by(PermissionRecord.code)
                )
            ).all()
            result.append(RoleView(role.code, role.name, role.description, tuple(permissions)))
        return tuple(result)

    async def user_exists(self, user_id: uuid.UUID) -> bool:
        return bool(await self.session.scalar(select(exists().where(UserRecord.id == user_id))))

    async def create_user(self, email: str, display_name: str, password_hash: str) -> uuid.UUID:
        if await self.session.scalar(select(exists().where(UserRecord.email == email))):
            raise ValueError("email exists")
        record = UserRecord(email=email, display_name=display_name, password_hash=password_hash)
        self.session.add(record)
        await self.session.flush()
        return record.id

    async def create_organization_owner(
        self,
        *,
        organization_slug: str,
        organization_name: str,
        timezone: str,
        email: str,
        display_name: str,
        password_hash: str,
    ) -> tuple[uuid.UUID, uuid.UUID]:
        conflict = await self.session.scalar(
            select(
                or_(
                    exists().where(OrganizationRecord.slug == organization_slug),
                    exists().where(UserRecord.email == email),
                )
            )
        )
        if conflict:
            raise ValueError("organization or user exists")
        owner_role_id = await self.session.scalar(
            select(RoleRecord.id).where(RoleRecord.code == "OWNER")
        )
        if owner_role_id is None:
            raise RuntimeError("RBAC seed must run before owner bootstrap")
        organization = OrganizationRecord(
            slug=organization_slug, name=organization_name, timezone=timezone
        )
        user = UserRecord(email=email, display_name=display_name, password_hash=password_hash)
        self.session.add_all((organization, user))
        await self.session.flush()
        self.session.add(
            RoleAssignmentRecord(
                organization_id=organization.id,
                user_id=user.id,
                role_id=owner_role_id,
                assigned_by_user_id=user.id,
            )
        )
        return organization.id, user.id

    async def grant_role(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        role_code: str,
        actor_user_id: uuid.UUID,
        resource_type: ResourceType | None,
        resource_id: uuid.UUID | None,
    ) -> RoleGrant:
        role_id = await self.session.scalar(
            select(RoleRecord.id).where(RoleRecord.code == role_code)
        )
        if role_id is None:
            raise LookupError(role_code)
        if resource_type is None or resource_id is None:
            existing = await self.session.scalar(
                select(RoleAssignmentRecord).where(
                    RoleAssignmentRecord.organization_id == organization_id,
                    RoleAssignmentRecord.user_id == user_id,
                    RoleAssignmentRecord.role_id == role_id,
                    RoleAssignmentRecord.revoked_at.is_(None),
                )
            )
            record: RoleAssignmentRecord | ResourceAssignmentRecord
            record = existing or RoleAssignmentRecord(
                organization_id=organization_id,
                user_id=user_id,
                role_id=role_id,
                assigned_by_user_id=actor_user_id,
            )
        else:
            existing_resource = await self.session.scalar(
                select(ResourceAssignmentRecord).where(
                    ResourceAssignmentRecord.organization_id == organization_id,
                    ResourceAssignmentRecord.user_id == user_id,
                    ResourceAssignmentRecord.role_id == role_id,
                    ResourceAssignmentRecord.resource_type == resource_type.value,
                    ResourceAssignmentRecord.resource_id == resource_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                )
            )
            record = existing_resource or ResourceAssignmentRecord(
                organization_id=organization_id,
                user_id=user_id,
                role_id=role_id,
                resource_type=resource_type.value,
                resource_id=resource_id,
                assigned_by_user_id=actor_user_id,
            )
        if record not in self.session:
            self.session.add(record)
            await self.session.flush()
        return RoleGrant(
            id=record.id,
            user_id=user_id,
            role_code=role_code,
            resource_type=resource_type,
            resource_id=resource_id,
            created_at=record.created_at,
        )

    async def append_audit(self, event: AuditEvent) -> None:
        self.session.add(
            AuditEventRecord(
                organization_id=event.organization_id,
                actor_user_id=event.actor_user_id,
                event_type=event.event_type,
                outcome=event.outcome,
                target_type=event.target_type,
                target_id=event.target_id,
                correlation_id=event.correlation_id,
                identifier_hash=event.identifier_hash,
                details=event.details,
                **({"occurred_at": event.occurred_at} if event.occurred_at else {}),
            )
        )

    async def list_audit_events(
        self, organization_id: uuid.UUID, *, limit: int, before: datetime | None
    ) -> tuple[AuditEventView, ...]:
        statement = select(AuditEventRecord).where(
            AuditEventRecord.organization_id == organization_id
        )
        if before is not None:
            statement = statement.where(AuditEventRecord.occurred_at < before)
        records = (
            await self.session.scalars(
                statement.order_by(AuditEventRecord.occurred_at.desc()).limit(limit)
            )
        ).all()
        return tuple(
            AuditEventView(
                id=record.id,
                event_type=record.event_type,
                outcome=record.outcome,
                actor_user_id=record.actor_user_id,
                target_type=record.target_type,
                target_id=record.target_id,
                correlation_id=record.correlation_id,
                details=record.details,
                occurred_at=record.occurred_at,
            )
            for record in records
        )

    async def seed_role(self, code: str, name: str, description: str) -> uuid.UUID:
        record = await self.session.scalar(select(RoleRecord).where(RoleRecord.code == code))
        if record is None:
            record = RoleRecord(code=code, name=name, description=description, is_system=True)
            self.session.add(record)
            await self.session.flush()
        else:
            record.name = name
            record.description = description
        return record.id

    async def seed_permission(self, code: str, description: str) -> uuid.UUID:
        record = await self.session.scalar(
            select(PermissionRecord).where(PermissionRecord.code == code)
        )
        if record is None:
            record = PermissionRecord(code=code, description=description)
            self.session.add(record)
            await self.session.flush()
        else:
            record.description = description
        return record.id

    async def seed_role_permission(self, role_id: uuid.UUID, permission_id: uuid.UUID) -> None:
        present = await self.session.scalar(
            select(
                exists().where(
                    RolePermissionRecord.role_id == role_id,
                    RolePermissionRecord.permission_id == permission_id,
                )
            )
        )
        if not present:
            self.session.add(RolePermissionRecord(role_id=role_id, permission_id=permission_id))


class SqlAlchemyUnitOfWorkFactory:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemySecurityUnitOfWork:
        return SqlAlchemySecurityUnitOfWork(self._session_factory)
