from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, Field

from ad_ops.domains.publishing.entities import (
    AdvertisementView,
    ContentVersionView,
    PublicationJobView,
)
from ad_ops.domains.publishing.service import PublishingService
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.entrypoints.api.services import ApiServices

router = APIRouter(prefix="/v1", tags=["publishing"])


class AdvertisementRequest(BaseModel):
    order_id: UUID


class ContentVersionRequest(BaseModel):
    body: dict[str, object]


class ScheduleRequest(BaseModel):
    channel_id: UUID
    reservation_id: UUID
    content_version_id: UUID
    scheduled_at: datetime


class TransitionRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class RescheduleRequest(TransitionRequest):
    scheduled_at: datetime


def service(request: Request) -> PublishingService:
    return cast(ApiServices, request.app.state.api_services).publishing


def mutate(request: Request, principal: CurrentPrincipal, csrf: str | None) -> None:
    require_csrf(request, principal, csrf)


@router.post("/advertisements", status_code=201, response_model=AdvertisementView)
async def create_advertisement(
    body: AdvertisementRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).create_advertisement(principal, body.order_id, idempotency_key)


@router.post(
    "/advertisements/{advertisement_id}/content-versions",
    status_code=201,
    response_model=ContentVersionView,
)
async def add_content_version(
    advertisement_id: UUID,
    body: ContentVersionRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).add_content_version(
        principal, advertisement_id, body.body, idempotency_key
    )


@router.post(
    "/advertisement-content-versions/{content_version_id}/approval",
    response_model=ContentVersionView,
)
async def approve_content(
    content_version_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).approve_content(principal, content_version_id)


@router.post(
    "/advertisements/{advertisement_id}/publication-jobs",
    status_code=201,
    response_model=PublicationJobView,
)
async def schedule_publication(
    advertisement_id: UUID,
    body: ScheduleRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).schedule(
        principal,
        advertisement_id,
        body.channel_id,
        body.reservation_id,
        body.content_version_id,
        body.scheduled_at,
    )


@router.post("/publication-jobs/{job_id}/cancel", response_model=PublicationJobView)
async def cancel_publication(
    job_id: UUID,
    body: TransitionRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).cancel(principal, job_id, body.reason)


@router.post("/publication-jobs/{job_id}/reschedule", response_model=PublicationJobView)
async def reschedule_publication(
    job_id: UUID,
    body: RescheduleRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).reschedule(principal, job_id, body.scheduled_at, body.reason)


@router.get("/publication-jobs/dead-letters", response_model=list[PublicationJobView])
async def list_dead_letters(request: Request, principal: CurrentPrincipal) -> object:
    return await service(request).dead_letters(principal)
