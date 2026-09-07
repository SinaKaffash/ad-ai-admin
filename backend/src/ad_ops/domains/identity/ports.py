from collections.abc import Callable
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent, AuditEventView
from ad_ops.domains.identity.entities import LoginIdentity, RoleGrant, RoleView, SessionIdentity
from ad_ops.domains.identity.permissions import Permission, ResourceType


class PasswordVerifier(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password_hash: str, password: str) -> bool: ...


class TokenProtector(Protocol):
    def issue(self) -> str: ...

    def digest(self, token: str) -> str: ...

    def equals_digest(self, token: str, digest: str) -> bool: ...


class LoginRateLimiter(Protocol):
    async def is_allowed(self, key: str) -> bool: ...

    async def record_failure(self, key: str) -> None: ...

    async def clear(self, key: str) -> None: ...


class SecurityUnitOfWork(Protocol):
    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...

    async def get_login_identity(
        self, organization_slug: str, email: str
    ) -> LoginIdentity | None: ...

    async def create_session(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        token_hash: str,
        csrf_token_hash: str,
        expires_at: datetime,
        ip_hash: str | None,
        user_agent_hash: str | None,
    ) -> UUID: ...

    async def get_session_identity(self, token_hash: str) -> SessionIdentity | None: ...

    async def revoke_session(self, session_id: UUID, reason: str) -> bool: ...

    async def has_permission(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        permission: Permission,
        resource_type: ResourceType | None = None,
        resource_id: UUID | None = None,
    ) -> bool: ...

    async def list_roles(self) -> tuple[RoleView, ...]: ...

    async def user_exists(self, user_id: UUID) -> bool: ...

    async def create_user(self, email: str, display_name: str, password_hash: str) -> UUID: ...

    async def create_organization_owner(
        self,
        *,
        organization_slug: str,
        organization_name: str,
        timezone: str,
        email: str,
        display_name: str,
        password_hash: str,
    ) -> tuple[UUID, UUID]: ...

    async def grant_role(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        role_code: str,
        actor_user_id: UUID,
        resource_type: ResourceType | None,
        resource_id: UUID | None,
    ) -> RoleGrant: ...

    async def append_audit(self, event: AuditEvent) -> None: ...

    async def list_audit_events(
        self, organization_id: UUID, *, limit: int, before: datetime | None
    ) -> tuple[AuditEventView, ...]: ...

    async def seed_role(self, code: str, name: str, description: str) -> UUID: ...

    async def seed_permission(self, code: str, description: str) -> UUID: ...

    async def seed_role_permission(self, role_id: UUID, permission_id: UUID) -> None: ...

    async def commit(self) -> None: ...


UnitOfWorkFactory = Callable[[], SecurityUnitOfWork]
