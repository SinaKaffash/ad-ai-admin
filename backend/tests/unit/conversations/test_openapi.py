from ad_ops.entrypoints.api.routers.conversations import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_inbox_contract_has_no_untrusted_tenant_field(settings: Settings) -> None:
    app = create_http_app(
        "api", settings=settings, readiness=ReadinessService((), timeout_seconds=0.1)
    )
    app.include_router(router)
    schema = app.openapi()

    assert "/v1/conversations" in schema["paths"]
    assert "/v1/conversations/{conversation_id}/takeover" in schema["paths"]
    assert "organization_id" not in schema["components"]["schemas"]["ModeRequest"]["properties"]
    assert (
        "organization_id" not in schema["components"]["schemas"]["AssignmentRequest"]["properties"]
    )
