from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from ad_ops.domains.identity.permissions import ResourceType


@dataclass(frozen=True, slots=True)
class LoginIdentity:
    organization_id: UUID
    organization_slug: str
    organization_name: str
    user_id: UUID
    email: str
    display_name: str
    password_hash: str
    user_disabled_at: datetime | None
    organization_disabled_at: datetime | None


@dataclass(frozen=True, slots=True)
class SessionIdentity:
    session_id: UUID
    organization_id: UUID
    organization_slug: str
    organization_name: str
    user_id: UUID
    email: str
    display_name: str
    csrf_token_hash: str
    expires_at: datetime
    revoked_at: datetime | None
    user_disabled_at: datetime | None
    organization_disabled_at: datetime | None


@dataclass(frozen=True, slots=True)
class Principal:
    session_id: UUID
    organization_id: UUID
    organization_slug: str
    organization_name: str
    user_id: UUID
    email: str
    display_name: str
    csrf_token_hash: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class SessionTokens:
    session_token: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class LoginResult:
    principal: Principal
    tokens: SessionTokens


@dataclass(frozen=True, slots=True)
class RoleView:
    code: str
    name: str
    description: str
    permissions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoleGrant:
    id: UUID
    user_id: UUID
    role_code: str
    resource_type: ResourceType | None
    resource_id: UUID | None
    created_at: datetime
