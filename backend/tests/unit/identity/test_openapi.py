from ad_ops.entrypoints.api.routers.identity import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_identity_openapi_documents_cookie_auth_and_tenant_safe_inputs(settings: Settings) -> None:
    app = create_http_app(
        "api", settings=settings, readiness=ReadinessService((), timeout_seconds=0.1)
    )
    app.include_router(router)

    schema = app.openapi()
    schemes = schema["components"]["securitySchemes"]
    assert schemes["APIKeyCookie"]["in"] == "cookie"
    assert schemes["APIKeyCookie"]["name"] == "ad_ops_session"

    schemas = schema["components"]["schemas"]
    assert "organization_id" not in schemas["CreateUserRequest"]["properties"]
    assert "organization_id" not in schemas["GrantRoleRequest"]["properties"]
    assert set(schemas["LoginRequest"]["required"]) == {
        "organization_slug",
        "email",
        "password",
    }
    assert schema["paths"]["/v1/organizations/current"]["get"]["security"] == [{"APIKeyCookie": []}]
    assert "403" in schema["paths"]["/v1/organizations/current"]["get"]["responses"]
    assert "503" in schema["paths"]["/v1/auth/login"]["post"]["responses"]
