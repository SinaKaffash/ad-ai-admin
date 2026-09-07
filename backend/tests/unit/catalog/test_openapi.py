from ad_ops.entrypoints.api.routers.catalog import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_catalog_openapi_has_concrete_contracts_and_no_tenant_inputs(settings: Settings) -> None:
    app = create_http_app(
        "api", settings=settings, readiness=ReadinessService((), timeout_seconds=0.1)
    )
    app.include_router(router)
    schema = app.openapi()

    schemas = schema["components"]["schemas"]
    for request_name in ("ChannelBody", "CreatePlanBody", "DraftUpdateBody"):
        assert "organization_id" not in schemas[request_name]["properties"]
    response = schema["paths"]["/v1/plan-versions/{version_id}/publish"]["post"]["responses"]["200"]
    assert response["content"]["application/json"]["schema"]["$ref"].endswith("PlanVersionResponse")
