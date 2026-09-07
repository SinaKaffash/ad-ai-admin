from ad_ops.entrypoints.api.routers.publishing import router
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def test_publishing_api_exposes_controlled_transitions_without_tenant_inputs(
    settings: Settings,
) -> None:
    app = create_http_app("api", settings=settings, readiness=ReadinessService((), 0.1))
    app.include_router(router)
    schema = app.openapi()

    for path in (
        "/v1/advertisements",
        "/v1/advertisements/{advertisement_id}/publication-jobs",
        "/v1/publication-jobs/{job_id}/cancel",
        "/v1/publication-jobs/{job_id}/reschedule",
        "/v1/publication-jobs/dead-letters",
    ):
        assert path in schema["paths"]
    for model in ("AdvertisementRequest", "ContentVersionRequest", "ScheduleRequest"):
        assert "organization_id" not in schema["components"]["schemas"][model]["properties"]
