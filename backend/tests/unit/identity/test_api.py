from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

from fastapi.testclient import TestClient

from ad_ops.domains.identity.entities import LoginResult, Principal, SessionTokens
from ad_ops.entrypoints.api.factory import create_api_app
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


class StubAuthentication:
    async def login(self, **kwargs: Any) -> LoginResult:
        expires_at = datetime.now(UTC) + timedelta(hours=1)
        principal = Principal(
            session_id=uuid4(),
            organization_id=uuid4(),
            organization_slug="example-org",
            organization_name="Example Organization",
            user_id=uuid4(),
            email="owner@example.com",
            display_name="Example Owner",
            csrf_token_hash="not-returned",
            expires_at=expires_at,
        )
        return LoginResult(
            principal,
            SessionTokens("raw-session-token", "raw-csrf-token", expires_at),
        )


class StubServices:
    authentication = StubAuthentication()


def test_login_sets_hardened_session_and_csrf_cookies(settings: Settings) -> None:
    app = create_api_app(
        settings=settings,
        readiness=ReadinessService((), timeout_seconds=0.1),
        api_services=cast(ApiServices, StubServices()),
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/login",
            json={
                "organization_slug": "example-org",
                "email": "owner@example.com",
                "password": "correct horse battery staple",
            },
        )

    assert response.status_code == 200, response.text
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(cookie for cookie in cookies if cookie.startswith("ad_ops_session="))
    csrf_cookie = next(cookie for cookie in cookies if cookie.startswith("ad_ops_csrf="))
    assert "HttpOnly" in session_cookie
    assert "SameSite=strict" in session_cookie
    assert "HttpOnly" not in csrf_cookie
    assert "SameSite=strict" in csrf_cookie
    assert "raw-session-token" not in response.text
    assert "raw-csrf-token" not in response.text
