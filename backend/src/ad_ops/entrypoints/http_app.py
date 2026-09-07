"""Shared HTTP process factory for the API and webhook entry points."""

import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from ad_ops import __version__
from ad_ops.infrastructure.config import Settings, get_settings
from ad_ops.infrastructure.logging import CORRELATION_ID, configure_logging
from ad_ops.infrastructure.readiness import DependencyResources, ReadinessService
from ad_ops.shared.errors import ApplicationError

logger = logging.getLogger(__name__)
CORRELATION_HEADER = "X-Correlation-ID"
_VALID_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    version: str


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "failed"]]


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        requested_id = request.headers.get(CORRELATION_HEADER, "")
        correlation_id = (
            requested_id if _VALID_CORRELATION_ID.fullmatch(requested_id) else str(uuid.uuid4())
        )
        token = CORRELATION_ID.set(correlation_id)
        try:
            response = await call_next(request)
            response.headers[CORRELATION_HEADER] = correlation_id
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            logger.info(
                "request completed",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": response.status_code,
                    }
                },
            )
            return response
        finally:
            CORRELATION_ID.reset(token)


async def read_bounded_body(request: Request, max_bytes: int, error_code: str) -> bytes:
    """Read an HTTP body without allowing chunked transfer to bypass the size limit."""

    chunks: list[bytes] = []
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > max_bytes:
            raise ApplicationError(error_code, "The request payload is too large.", 413)
        chunks.append(chunk)
    return b"".join(chunks)


def create_http_app(
    process_name: str,
    *,
    settings: Settings | None = None,
    readiness: ReadinessService | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)
    resources: DependencyResources | None = None
    if readiness is None:
        resources = DependencyResources(resolved_settings)
        readiness = resources.readiness_service()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info("process started", extra={"fields": {"process": process_name}})
        try:
            yield
        finally:
            if resources is not None:
                await resources.close()
            logger.info("process stopped", extra={"fields": {"process": process_name}})

    app = FastAPI(
        title=f"AI Advertising Operations {process_name.title()}",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if resolved_settings.environment == "production" else "/docs",
        redoc_url=None if resolved_settings.environment == "production" else "/redoc",
        openapi_url=None if resolved_settings.environment == "production" else "/openapi.json",
    )
    app.state.settings = resolved_settings
    app.state.dependencies = resources
    app.add_middleware(CorrelationIdMiddleware)

    @app.exception_handler(ApplicationError)
    async def application_error_handler(_: Request, exc: ApplicationError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    router = APIRouter(tags=["system"])

    @router.get("/health/live", response_model=LiveResponse)
    async def live() -> LiveResponse:
        return LiveResponse(service=process_name, version=__version__)

    @router.get(
        "/health/ready",
        response_model=ReadyResponse,
        responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyResponse}},
    )
    async def ready() -> ReadyResponse | JSONResponse:
        result = await readiness.check()
        payload = ReadyResponse(
            status="ready" if result.ready else "not_ready",
            checks=result.checks,
        )
        if not result.ready:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=payload.model_dump(),
            )
        return payload

    app.include_router(router)
    return app
