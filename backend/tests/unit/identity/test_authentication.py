from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ad_ops.domains.identity.service import AuthenticationService
from ad_ops.shared.errors import ApplicationError
from tests.fakes import (
    FakePasswordVerifier,
    FakeRateLimiter,
    FakeTokenProtector,
    FakeUnitOfWork,
    login_identity,
)


def service(uow: FakeUnitOfWork, limiter: FakeRateLimiter | None = None) -> AuthenticationService:
    return AuthenticationService(
        lambda: uow,
        FakePasswordVerifier(),
        FakeTokenProtector(),
        FakeTokenProtector(),
        limiter or FakeRateLimiter(),
        session_ttl_seconds=3600,
    )


@pytest.mark.asyncio
async def test_login_issues_opaque_session_and_audits_success() -> None:
    uow = FakeUnitOfWork()
    uow.login_identity = login_identity()
    limiter = FakeRateLimiter()

    result = await service(uow, limiter).login(
        organization_slug="EXAMPLE-ORG",
        email="OWNER@EXAMPLE.TEST",
        password="correct horse battery staple",
        correlation_id="request-1",
        client_ip="127.0.0.1",
        user_agent="test",
    )

    assert result.tokens.session_token == "opaque-token-1"
    assert uow.last_session_token_hash == FakeTokenProtector().digest("opaque-token-1")
    assert uow.last_session_token_hash != result.tokens.session_token
    assert uow.events[-1].event_type == "AUTH_LOGIN_SUCCEEDED"
    assert uow.events[-1].organization_id == uow.login_identity.organization_id
    assert uow.commits == 1
    assert limiter.cleared == 1


@pytest.mark.asyncio
async def test_committed_login_survives_best_effort_rate_limit_clear_failure() -> None:
    class ClearFailureRateLimiter(FakeRateLimiter):
        async def clear(self, key: str) -> None:
            raise ConnectionError("redis unavailable")

    uow = FakeUnitOfWork()
    uow.login_identity = login_identity()

    result = await service(uow, ClearFailureRateLimiter()).login(
        organization_slug="example-org",
        email="owner@example.test",
        password="correct horse battery staple",
        correlation_id="request-clear-failure",
        client_ip=None,
        user_agent=None,
    )

    assert result.tokens.session_token
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_invalid_login_has_generic_error_and_hashed_audit_identifier() -> None:
    uow = FakeUnitOfWork()
    limiter = FakeRateLimiter()

    with pytest.raises(ApplicationError) as captured:
        await service(uow, limiter).login(
            organization_slug="unknown",
            email="person@example.test",
            password="wrong-password",
            correlation_id="request-2",
            client_ip="127.0.0.1",
            user_agent=None,
        )

    assert captured.value.code == "INVALID_CREDENTIALS"
    assert uow.events[-1].event_type == "AUTH_LOGIN_FAILED"
    assert uow.events[-1].identifier_hash
    assert "person@example.test" not in str(uow.events[-1])
    assert limiter.failures == 1


@pytest.mark.asyncio
async def test_disabled_user_cannot_login() -> None:
    uow = FakeUnitOfWork()
    uow.login_identity = login_identity(disabled=True)

    with pytest.raises(ApplicationError) as captured:
        await service(uow).login(
            organization_slug="example-org",
            email="owner@example.test",
            password="correct horse battery staple",
            correlation_id="request-3",
            client_ip=None,
            user_agent=None,
        )

    assert captured.value.code == "ACCOUNT_DISABLED"
    assert uow.events[-1].details == {"reason": "ACCOUNT_DISABLED"}


@pytest.mark.asyncio
async def test_revoked_session_is_rejected() -> None:
    uow = FakeUnitOfWork()
    uow.login_identity = login_identity()
    auth = service(uow)
    login = await auth.login(
        organization_slug="example-org",
        email="owner@example.test",
        password="correct horse battery staple",
        correlation_id="request-4",
        client_ip=None,
        user_agent=None,
    )
    token_hash = FakeTokenProtector().digest("opaque-token-1")
    active = uow.sessions[token_hash]
    uow.sessions[token_hash] = replace(active, revoked_at=datetime.now(UTC))

    with pytest.raises(ApplicationError) as revoked:
        await auth.authenticate(login.tokens.session_token)

    assert revoked.value.code == "SESSION_REVOKED"


@pytest.mark.asyncio
async def test_expired_and_disabled_sessions_are_rejected() -> None:
    uow = FakeUnitOfWork()
    uow.login_identity = login_identity()
    auth = service(uow)
    login = await auth.login(
        organization_slug="example-org",
        email="owner@example.test",
        password="correct horse battery staple",
        correlation_id="request-session-state",
        client_ip=None,
        user_agent=None,
    )
    token_hash = FakeTokenProtector().digest(login.tokens.session_token)
    active = uow.sessions[token_hash]
    uow.sessions[token_hash] = replace(active, expires_at=datetime.now(UTC))
    with pytest.raises(ApplicationError) as expired:
        await auth.authenticate(login.tokens.session_token)
    assert expired.value.code == "SESSION_EXPIRED"

    uow.sessions[token_hash] = replace(
        active, user_disabled_at=datetime.now(UTC), expires_at=login.tokens.expires_at
    )
    with pytest.raises(ApplicationError) as disabled:
        await auth.authenticate(login.tokens.session_token)
    assert disabled.value.code == "ACCOUNT_DISABLED"


def test_csrf_token_must_match_session_digest() -> None:
    uow = FakeUnitOfWork()
    auth = service(uow)
    current = login_identity()
    from ad_ops.domains.identity.entities import Principal

    principal = Principal(
        session_id=current.user_id,
        organization_id=current.organization_id,
        organization_slug=current.organization_slug,
        organization_name=current.organization_name,
        user_id=current.user_id,
        email=current.email,
        display_name=current.display_name,
        csrf_token_hash=FakeTokenProtector().digest("valid-csrf"),
        expires_at=datetime.now(UTC),
    )

    auth.require_csrf(principal, "valid-csrf")
    with pytest.raises(ApplicationError) as captured:
        auth.require_csrf(principal, "wrong")
    assert captured.value.code == "CSRF_VALIDATION_FAILED"
