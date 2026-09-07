import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Self
from uuid import UUID, uuid4

from ad_ops.domains.audit.entities import AuditEvent, AuditEventView
from ad_ops.domains.identity.entities import (
    LoginIdentity,
    Principal,
    RoleGrant,
    RoleView,
    SessionIdentity,
)
from ad_ops.domains.identity.permissions import Permission, ResourceType


class FakePasswordVerifier:
    def hash(self, password: str) -> str:
        return f"hashed:{password}"

    def verify(self, password_hash: str, password: str) -> bool:
        return password_hash == self.hash(password)


class FakeTokenProtector:
    def __init__(self) -> None:
        self._counter = 0

    def issue(self) -> str:
        self._counter += 1
        return f"opaque-token-{self._counter}"

    def digest(self, token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def equals_digest(self, token: str, digest: str) -> bool:
        return self.digest(token) == digest


class FakeRateLimiter:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.failures = 0
        self.cleared = 0

    async def is_allowed(self, key: str) -> bool:
        return self.allowed

    async def record_failure(self, key: str) -> None:
        self.failures += 1

    async def clear(self, key: str) -> None:
        self.cleared += 1


class FakeUnitOfWork:
    def __init__(self) -> None:
        self.login_identity: LoginIdentity | None = None
        self.sessions: dict[str, SessionIdentity] = {}
        self.permissions: set[tuple[UUID, UUID, Permission, ResourceType | None, UUID | None]] = (
            set()
        )
        self.events: list[AuditEvent] = []
        self.audit_views: tuple[AuditEventView, ...] = ()
        self.roles: tuple[RoleView, ...] = ()
        self.users: set[UUID] = set()
        self.grants: list[RoleGrant] = []
        self.seeded_roles: dict[str, UUID] = {}
        self.seeded_permissions: dict[str, UUID] = {}
        self.seeded_links: set[tuple[UUID, UUID]] = set()
        self.commits = 0
        self.last_session_token_hash: str | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def get_login_identity(self, organization_slug: str, email: str) -> LoginIdentity | None:
        identity = self.login_identity
        if identity and identity.organization_slug == organization_slug and identity.email == email:
            return identity
        return None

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
    ) -> UUID:
        identity = self.login_identity
        assert identity is not None
        session_id = uuid4()
        self.last_session_token_hash = token_hash
        self.sessions[token_hash] = SessionIdentity(
            session_id=session_id,
            organization_id=organization_id,
            organization_slug=identity.organization_slug,
            organization_name=identity.organization_name,
            user_id=user_id,
            email=identity.email,
            display_name=identity.display_name,
            csrf_token_hash=csrf_token_hash,
            expires_at=expires_at,
            revoked_at=None,
            user_disabled_at=identity.user_disabled_at,
            organization_disabled_at=identity.organization_disabled_at,
        )
        return session_id

    async def get_session_identity(self, token_hash: str) -> SessionIdentity | None:
        return self.sessions.get(token_hash)

    async def revoke_session(self, session_id: UUID, reason: str) -> bool:
        for token_hash, session in self.sessions.items():
            if session.session_id == session_id:
                self.sessions[token_hash] = replace(session, revoked_at=datetime.now(UTC))
                return True
        return False

    async def has_permission(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        permission: Permission,
        resource_type: ResourceType | None = None,
        resource_id: UUID | None = None,
    ) -> bool:
        organization_grant = (organization_id, user_id, permission, None, None)
        resource_grant = (organization_id, user_id, permission, resource_type, resource_id)
        return organization_grant in self.permissions or (
            resource_type is not None
            and resource_id is not None
            and resource_grant in self.permissions
        )

    async def list_roles(self) -> tuple[RoleView, ...]:
        return self.roles

    async def user_exists(self, user_id: UUID) -> bool:
        return user_id in self.users

    async def create_user(self, email: str, display_name: str, password_hash: str) -> UUID:
        user_id = uuid4()
        self.users.add(user_id)
        return user_id

    async def create_organization_owner(
        self,
        *,
        organization_slug: str,
        organization_name: str,
        timezone: str,
        email: str,
        display_name: str,
        password_hash: str,
    ) -> tuple[UUID, UUID]:
        return uuid4(), uuid4()

    async def grant_role(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        role_code: str,
        actor_user_id: UUID,
        resource_type: ResourceType | None,
        resource_id: UUID | None,
    ) -> RoleGrant:
        grant = RoleGrant(
            id=uuid4(),
            user_id=user_id,
            role_code=role_code,
            resource_type=resource_type,
            resource_id=resource_id,
            created_at=datetime.now(UTC),
        )
        self.grants.append(grant)
        return grant

    async def append_audit(self, event: AuditEvent) -> None:
        self.events.append(event)

    async def list_audit_events(
        self, organization_id: UUID, *, limit: int, before: datetime | None
    ) -> tuple[AuditEventView, ...]:
        return self.audit_views[:limit]

    async def seed_role(self, code: str, name: str, description: str) -> UUID:
        return self.seeded_roles.setdefault(code, uuid4())

    async def seed_permission(self, code: str, description: str) -> UUID:
        return self.seeded_permissions.setdefault(code, uuid4())

    async def seed_role_permission(self, role_id: UUID, permission_id: UUID) -> None:
        self.seeded_links.add((role_id, permission_id))


def login_identity(*, disabled: bool = False) -> LoginIdentity:
    return LoginIdentity(
        organization_id=uuid4(),
        organization_slug="example-org",
        organization_name="Example Organization",
        user_id=uuid4(),
        email="owner@example.test",
        display_name="Example Owner",
        password_hash="hashed:correct horse battery staple",
        user_disabled_at=datetime.now(UTC) if disabled else None,
        organization_disabled_at=None,
    )


def principal(*, organization_id: UUID | None = None, user_id: UUID | None = None) -> Principal:
    return Principal(
        session_id=uuid4(),
        organization_id=organization_id or uuid4(),
        organization_slug="example-org",
        organization_name="Example Organization",
        user_id=user_id or uuid4(),
        email="user@example.test",
        display_name="Example User",
        csrf_token_hash="digest:csrf",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
