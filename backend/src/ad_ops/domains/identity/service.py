"""Authentication and authorization application services.

Transport adapters pass an authenticated principal; organization scope is never accepted from
request payloads. Consequential mutations re-check permission inside the same unit of work that
writes state and audit data.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent, AuditEventView
from ad_ops.domains.identity.entities import (
    LoginResult,
    Principal,
    RoleGrant,
    RoleView,
    SessionTokens,
)
from ad_ops.domains.identity.permissions import Permission, ResourceType
from ad_ops.domains.identity.ports import (
    LoginRateLimiter,
    PasswordVerifier,
    TokenProtector,
    UnitOfWorkFactory,
)
from ad_ops.domains.identity.security import validate_password
from ad_ops.shared.errors import ApplicationError, authentication_error, permission_denied

logger = logging.getLogger(__name__)


class AuthenticationService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        password_verifier: PasswordVerifier,
        session_tokens: TokenProtector,
        audit_hasher: TokenProtector,
        rate_limiter: LoginRateLimiter,
        *,
        session_ttl_seconds: int,
    ) -> None:
        self._uow_factory = uow_factory
        self._passwords = password_verifier
        self._session_tokens = session_tokens
        self._audit_hasher = audit_hasher
        self._rate_limiter = rate_limiter
        self._session_ttl = timedelta(seconds=session_ttl_seconds)
        self._dummy_hash = password_verifier.hash("not-a-real-password-value")

    async def login(
        self,
        *,
        organization_slug: str,
        email: str,
        password: str,
        correlation_id: str,
        client_ip: str | None,
        user_agent: str | None,
    ) -> LoginResult:
        normalized_slug = organization_slug.strip().lower()
        normalized_email = email.strip().lower()
        identifier_hash = self._audit_hasher.digest(f"{normalized_slug}|{normalized_email}")
        rate_key = self._audit_hasher.digest(f"{identifier_hash}|{client_ip or 'unknown'}")
        try:
            allowed = await self._rate_limiter.is_allowed(rate_key)
        except Exception as exc:
            raise ApplicationError(
                "AUTH_RATE_LIMIT_UNAVAILABLE",
                "Authentication is temporarily unavailable.",
                503,
            ) from exc
        if not allowed:
            raise ApplicationError("AUTH_RATE_LIMITED", "Too many login attempts.", 429)

        async with self._uow_factory() as uow:
            identity = await uow.get_login_identity(normalized_slug, normalized_email)
            password_hash = identity.password_hash if identity is not None else self._dummy_hash
            password_valid = self._passwords.verify(password_hash, password)
            if identity is None or not password_valid:
                await uow.append_audit(
                    AuditEvent(
                        event_type="AUTH_LOGIN_FAILED",
                        outcome="FAILURE",
                        organization_id=identity.organization_id if identity else None,
                        correlation_id=correlation_id,
                        identifier_hash=identifier_hash,
                        details={"reason": "INVALID_CREDENTIALS"},
                    )
                )
                await uow.commit()
                await self._record_failed_attempt(rate_key)
                raise ApplicationError("INVALID_CREDENTIALS", "Invalid credentials.", 401)

            if (
                identity.user_disabled_at is not None
                or identity.organization_disabled_at is not None
            ):
                await uow.append_audit(
                    AuditEvent(
                        event_type="AUTH_LOGIN_FAILED",
                        outcome="DENIED",
                        organization_id=identity.organization_id,
                        actor_user_id=identity.user_id,
                        correlation_id=correlation_id,
                        identifier_hash=identifier_hash,
                        details={"reason": "ACCOUNT_DISABLED"},
                    )
                )
                await uow.commit()
                await self._record_failed_attempt(rate_key)
                raise ApplicationError("ACCOUNT_DISABLED", "This account is disabled.", 403)

            session_token = self._session_tokens.issue()
            csrf_token = self._session_tokens.issue()
            expires_at = datetime.now(UTC) + self._session_ttl
            session_id = await uow.create_session(
                organization_id=identity.organization_id,
                user_id=identity.user_id,
                token_hash=self._session_tokens.digest(session_token),
                csrf_token_hash=self._session_tokens.digest(csrf_token),
                expires_at=expires_at,
                ip_hash=self._hash_optional(client_ip),
                user_agent_hash=self._hash_optional(user_agent),
            )
            await uow.append_audit(
                AuditEvent(
                    event_type="AUTH_LOGIN_SUCCEEDED",
                    outcome="SUCCESS",
                    organization_id=identity.organization_id,
                    actor_user_id=identity.user_id,
                    target_type="session",
                    target_id=session_id,
                    correlation_id=correlation_id,
                )
            )
            await uow.commit()

        try:
            await self._rate_limiter.clear(rate_key)
        except Exception:
            # The durable session and audit event are already committed. Failure to clear the
            # best-effort Redis counter must not turn a successful login into a client-visible
            # failure or encourage the client to create another session.
            logger.warning("login_rate_limit_clear_failed", exc_info=True)
        principal = Principal(
            session_id=session_id,
            organization_id=identity.organization_id,
            organization_slug=identity.organization_slug,
            organization_name=identity.organization_name,
            user_id=identity.user_id,
            email=identity.email,
            display_name=identity.display_name,
            csrf_token_hash=self._session_tokens.digest(csrf_token),
            expires_at=expires_at,
        )
        return LoginResult(
            principal=principal,
            tokens=SessionTokens(session_token, csrf_token, expires_at),
        )

    async def authenticate(self, session_token: str | None) -> Principal:
        if not session_token:
            raise authentication_error()
        token_hash = self._session_tokens.digest(session_token)
        async with self._uow_factory() as uow:
            session = await uow.get_session_identity(token_hash)
        if session is None:
            raise authentication_error()
        if session.revoked_at is not None:
            raise ApplicationError("SESSION_REVOKED", "The session has been revoked.", 401)
        if session.expires_at <= datetime.now(UTC):
            raise ApplicationError("SESSION_EXPIRED", "The session has expired.", 401)
        if session.user_disabled_at is not None or session.organization_disabled_at is not None:
            raise ApplicationError("ACCOUNT_DISABLED", "This account is disabled.", 403)
        return Principal(
            session_id=session.session_id,
            organization_id=session.organization_id,
            organization_slug=session.organization_slug,
            organization_name=session.organization_name,
            user_id=session.user_id,
            email=session.email,
            display_name=session.display_name,
            csrf_token_hash=session.csrf_token_hash,
            expires_at=session.expires_at,
        )

    def require_csrf(self, principal: Principal, csrf_token: str | None) -> None:
        if not csrf_token or not self._session_tokens.equals_digest(
            csrf_token, principal.csrf_token_hash
        ):
            raise ApplicationError("CSRF_VALIDATION_FAILED", "CSRF validation failed.", 403)

    async def logout(self, principal: Principal, correlation_id: str) -> None:
        async with self._uow_factory() as uow:
            await uow.revoke_session(principal.session_id, "USER_LOGOUT")
            await uow.append_audit(
                AuditEvent(
                    event_type="AUTH_LOGOUT",
                    outcome="SUCCESS",
                    organization_id=principal.organization_id,
                    actor_user_id=principal.user_id,
                    target_type="session",
                    target_id=principal.session_id,
                    correlation_id=correlation_id,
                )
            )
            await uow.commit()

    async def _record_failed_attempt(self, rate_key: str) -> None:
        try:
            await self._rate_limiter.record_failure(rate_key)
        except Exception as exc:
            raise ApplicationError(
                "AUTH_RATE_LIMIT_UNAVAILABLE",
                "Authentication is temporarily unavailable.",
                503,
            ) from exc

    def _hash_optional(self, value: str | None) -> str | None:
        return self._audit_hasher.digest(value) if value else None


class AuthorizationService:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def require(
        self,
        principal: Principal,
        permission: Permission,
        *,
        resource_type: ResourceType | None = None,
        resource_id: UUID | None = None,
    ) -> None:
        async with self._uow_factory() as uow:
            allowed = await uow.has_permission(
                organization_id=principal.organization_id,
                user_id=principal.user_id,
                permission=permission,
                resource_type=resource_type,
                resource_id=resource_id,
            )
        if not allowed:
            raise permission_denied()


class IdentityAdministrationService:
    def __init__(self, uow_factory: UnitOfWorkFactory, password_verifier: PasswordVerifier) -> None:
        self._uow_factory = uow_factory
        self._passwords = password_verifier

    async def create_user(
        self,
        principal: Principal,
        *,
        email: str,
        display_name: str,
        password: str,
        correlation_id: str,
    ) -> UUID:
        validate_password(password)
        normalized_email = email.strip().lower()
        async with self._uow_factory() as uow:
            if not await uow.has_permission(
                organization_id=principal.organization_id,
                user_id=principal.user_id,
                permission=Permission.IDENTITY_USER_CREATE,
            ):
                raise permission_denied()
            try:
                user_id = await uow.create_user(
                    normalized_email, display_name.strip(), self._passwords.hash(password)
                )
            except ValueError as exc:
                raise ApplicationError(
                    "EMAIL_ALREADY_EXISTS", "Email is already in use.", 409
                ) from exc
            await uow.append_audit(
                AuditEvent(
                    event_type="IDENTITY_USER_CREATED",
                    outcome="SUCCESS",
                    organization_id=principal.organization_id,
                    actor_user_id=principal.user_id,
                    target_type="user",
                    target_id=user_id,
                    correlation_id=correlation_id,
                )
            )
            await uow.commit()
            return user_id

    async def list_roles(self, principal: Principal) -> tuple[RoleView, ...]:
        async with self._uow_factory() as uow:
            if not await uow.has_permission(
                organization_id=principal.organization_id,
                user_id=principal.user_id,
                permission=Permission.IDENTITY_ROLE_READ,
            ):
                raise permission_denied()
            return await uow.list_roles()

    async def grant_role(
        self,
        principal: Principal,
        *,
        user_id: UUID,
        role_code: str,
        resource_type: ResourceType | None,
        resource_id: UUID | None,
        correlation_id: str,
    ) -> RoleGrant:
        if (resource_type is None) != (resource_id is None):
            raise ApplicationError(
                "INVALID_RESOURCE_SCOPE",
                "Resource type and resource ID must be supplied together.",
                422,
            )
        async with self._uow_factory() as uow:
            if not await uow.has_permission(
                organization_id=principal.organization_id,
                user_id=principal.user_id,
                permission=Permission.IDENTITY_ROLE_ASSIGN,
            ):
                raise permission_denied()
            if not await uow.user_exists(user_id):
                raise ApplicationError("USER_NOT_FOUND", "User was not found.", 404)
            try:
                grant = await uow.grant_role(
                    organization_id=principal.organization_id,
                    user_id=user_id,
                    role_code=role_code,
                    actor_user_id=principal.user_id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                )
            except LookupError as exc:
                raise ApplicationError("ROLE_NOT_FOUND", "Role was not found.", 404) from exc
            await uow.append_audit(
                AuditEvent(
                    event_type="IDENTITY_ROLE_GRANTED",
                    outcome="SUCCESS",
                    organization_id=principal.organization_id,
                    actor_user_id=principal.user_id,
                    target_type="user",
                    target_id=user_id,
                    correlation_id=correlation_id,
                    details={
                        "role_code": role_code,
                        "scope": resource_type.value if resource_type else "ORGANIZATION",
                        "resource_id": str(resource_id) if resource_id else None,
                    },
                )
            )
            await uow.commit()
            return grant


class AuditQueryService:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def list_events(
        self,
        principal: Principal,
        *,
        limit: int,
        before: datetime | None,
        correlation_id: str,
    ) -> tuple[AuditEventView, ...]:
        async with self._uow_factory() as uow:
            if not await uow.has_permission(
                organization_id=principal.organization_id,
                user_id=principal.user_id,
                permission=Permission.AUDIT_READ,
            ):
                raise permission_denied()
            events = await uow.list_audit_events(
                principal.organization_id, limit=limit, before=before
            )
            await uow.append_audit(
                AuditEvent(
                    event_type="AUDIT_EVENTS_VIEWED",
                    outcome="SUCCESS",
                    organization_id=principal.organization_id,
                    actor_user_id=principal.user_id,
                    correlation_id=correlation_id,
                    details={"result_count": len(events)},
                )
            )
            await uow.commit()
            return events


class BootstrapOwnerService:
    """Explicit operator bootstrap with an interactively supplied password and no defaults."""

    def __init__(self, uow_factory: UnitOfWorkFactory, password_verifier: PasswordVerifier) -> None:
        self._uow_factory = uow_factory
        self._passwords = password_verifier

    async def create(
        self,
        *,
        organization_slug: str,
        organization_name: str,
        timezone: str,
        email: str,
        display_name: str,
        password: str,
    ) -> tuple[UUID, UUID]:
        validate_password(password)
        async with self._uow_factory() as uow:
            try:
                organization_id, user_id = await uow.create_organization_owner(
                    organization_slug=organization_slug.strip().lower(),
                    organization_name=organization_name.strip(),
                    timezone=timezone,
                    email=email.strip().lower(),
                    display_name=display_name.strip(),
                    password_hash=self._passwords.hash(password),
                )
            except ValueError as exc:
                raise ApplicationError(
                    "BOOTSTRAP_CONFLICT", "Organization or user already exists.", 409
                ) from exc
            await uow.append_audit(
                AuditEvent(
                    event_type="IDENTITY_OWNER_BOOTSTRAPPED",
                    outcome="SUCCESS",
                    organization_id=organization_id,
                    actor_user_id=user_id,
                    target_type="organization",
                    target_id=organization_id,
                )
            )
            await uow.commit()
            return organization_id, user_id
