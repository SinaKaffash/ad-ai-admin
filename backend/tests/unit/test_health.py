from collections.abc import Awaitable, Callable

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from ad_ops.entrypoints.http_app import create_http_app, read_bounded_body
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessProbe, ReadinessService
from ad_ops.shared.errors import ApplicationError


def readiness_service(
    statuses: dict[str, bool],
) -> ReadinessService:
    def build_check(succeeds: bool) -> Callable[[], Awaitable[None]]:
        async def check() -> None:
            if not succeeds:
                raise ConnectionError("sensitive internal connection detail")

        return check

    return ReadinessService(
        tuple(ReadinessProbe(name, build_check(succeeds)) for name, succeeds in statuses.items()),
        timeout_seconds=0.1,
    )


def test_liveness_does_not_depend_on_readiness(settings: Settings) -> None:
    app = create_http_app(
        "api", settings=settings, readiness=readiness_service({"postgres": False})
    )

    with TestClient(app) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "api", "version": "0.1.0"}


def test_readiness_reports_all_dependencies_healthy(settings: Settings) -> None:
    checks = {"postgres": True, "rabbitmq": True, "redis": True, "object_storage": True}
    app = create_http_app("api", settings=settings, readiness=readiness_service(checks))

    with TestClient(app) as client:
        response = client.get("/health/ready", headers={"X-Correlation-ID": "request-123"})

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {name: "ok" for name in checks}}
    assert response.headers["X-Correlation-ID"] == "request-123"


def test_readiness_failure_is_safe_and_uses_503(settings: Settings) -> None:
    app = create_http_app(
        "webhook",
        settings=settings,
        readiness=readiness_service({"postgres": True, "rabbitmq": False}),
    )

    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"postgres": "ok", "rabbitmq": "failed"},
    }
    assert "sensitive" not in response.text
    assert response.headers["X-Correlation-ID"]


def test_invalid_correlation_id_is_replaced(settings: Settings) -> None:
    app = create_http_app("api", settings=settings, readiness=readiness_service({}))

    with TestClient(app) as client:
        response = client.get("/health/live", headers={"X-Correlation-ID": "contains spaces"})

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] != "contains spaces"


def test_http_responses_have_baseline_security_headers(settings: Settings) -> None:
    app = create_http_app("api", settings=settings, readiness=readiness_service({}))

    with TestClient(app) as client:
        response = client.get("/health/live")

    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_production_disables_interactive_api_schema(settings: Settings) -> None:
    production = settings.model_copy(update={"environment": "production"})
    app = create_http_app("api", settings=production, readiness=readiness_service({}))

    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None


@pytest.mark.asyncio
async def test_bounded_body_rejects_chunked_payload_before_full_buffering() -> None:
    messages = iter(
        (
            {"type": "http.request", "body": b"1234", "more_body": True},
            {"type": "http.request", "body": b"5678", "more_body": False},
        )
    )

    async def receive() -> dict[str, object]:
        return next(messages)

    request = Request({"type": "http", "method": "POST", "path": "/"}, receive)
    with pytest.raises(ApplicationError) as oversized:
        await read_bounded_body(request, 6, "PAYLOAD_TOO_LARGE")

    assert oversized.value.code == "PAYLOAD_TOO_LARGE"
