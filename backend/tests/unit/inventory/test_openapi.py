from ad_ops.entrypoints.api.routers.inventory import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_inventory_openapi_requires_idempotency_and_has_no_tenant_input(settings: Settings) -> None:
    app = create_http_app(
        "api", settings=settings, readiness=ReadinessService((), timeout_seconds=0.1)
    )
    app.include_router(router)
    schema = app.openapi()
    hold = schema["paths"]["/v1/slots/{slot_id}/holds"]["post"]
    assert any(
        item["name"] == "Idempotency-Key" and item["required"] for item in hold["parameters"]
    )
    for name in ("SlotCreateRequest", "HoldCreateRequest", "BlockCreateRequest"):
        assert "organization_id" not in schema["components"]["schemas"][name]["properties"]
