from fastapi import FastAPI

from ad_ops.entrypoints.api.routers.catalog import router as catalog_router
from ad_ops.entrypoints.api.routers.commercial import router as commercial_router
from ad_ops.entrypoints.api.routers.conversations import router as conversations_router
from ad_ops.entrypoints.api.routers.identity import router as identity_router
from ad_ops.entrypoints.api.routers.inventory import router as inventory_router
from ad_ops.entrypoints.api.routers.publishing import router as publishing_router
from ad_ops.entrypoints.api.routers.workspace import router as workspace_router
from ad_ops.entrypoints.api.services import ApiServices, build_api_services
from ad_ops.entrypoints.http_app import create_http_app
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.readiness import ReadinessService


def create_api_app(
    *,
    settings: Settings | None = None,
    readiness: ReadinessService | None = None,
    api_services: ApiServices | None = None,
) -> FastAPI:
    app = create_http_app("api", settings=settings, readiness=readiness)
    resources = app.state.dependencies
    if api_services is None:
        if resources is None:
            raise ValueError("api_services are required when dependency resources are overridden")
        api_services = build_api_services(app.state.settings, resources)
    app.state.api_services = api_services
    app.include_router(workspace_router)
    app.include_router(identity_router)
    app.include_router(catalog_router)
    app.include_router(inventory_router)
    app.include_router(conversations_router)
    app.include_router(commercial_router)
    app.include_router(publishing_router)
    return app
