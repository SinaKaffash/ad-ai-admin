from ad_ops.entrypoints.api.routers.commercial import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_commercial_api_exposes_human_review_routes_without_tenant_inputs(
    settings: Settings,
) -> None:
    app = create_http_app("api", settings=settings, readiness=ReadinessService((), 0.1))
    app.include_router(router)
    schema = app.openapi()

    for path in (
        "/v1/quotations",
        "/v1/orders",
        "/v1/finance/receipts/{receipt_id}/decision",
        "/v1/channel-approvals/{approval_id}/decision",
    ):
        assert path in schema["paths"]
    for model in ("RequirementRequest", "QuotationRequest", "ReceiptDecisionRequest"):
        assert "organization_id" not in schema["components"]["schemas"][model]["properties"]
