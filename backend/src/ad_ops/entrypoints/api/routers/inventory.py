from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field

from ad_ops.domains.inventory.service import InventoryService
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.infrastructure.logging import CORRELATION_ID

router = APIRouter(prefix="/v1", tags=["inventory"])


class SlotCreateRequest(BaseModel):
    starts_at: datetime
    ends_at: datetime


class HoldCreateRequest(BaseModel):
    holder_reference: UUID


class BlockCreateRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class SlotResponse(BaseModel):
    id: UUID
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime
    state: str
    revision: int
    available: bool


class SlotCalendarResponse(SlotResponse):
    claim_type: str | None
    claim_id: UUID | None
    claim_expires_at: datetime | None
    block_reason: str | None


class IntervalAvailabilityResponse(BaseModel):
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime
    status: str
    slots: list[SlotCalendarResponse]


class HoldResponse(BaseModel):
    id: UUID
    slot_id: UUID
    holder_reference: UUID
    state: str
    expires_at: datetime
    created_at: datetime


class ReservationResponse(BaseModel):
    id: UUID
    slot_id: UUID
    hold_id: UUID
    holder_reference: UUID
    state: str
    created_at: datetime


class BlockResponse(BaseModel):
    id: UUID
    slot_id: UUID
    reason: str
    state: str
    created_at: datetime


def service(request: Request) -> InventoryService:
    return cast(ApiServices, request.app.state.api_services).inventory


@router.post("/channels/{channel_id}/slots", status_code=201, response_model=SlotResponse)
async def create_slot(
    channel_id: UUID,
    body: SlotCreateRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).create_slot(
        principal, channel_id, body.starts_at, body.ends_at, CORRELATION_ID.get()
    )


@router.get("/channels/{channel_id}/slots/availability", response_model=list[SlotResponse])
async def availability(
    channel_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    starts_at: Annotated[datetime, Query()],
    ends_at: Annotated[datetime, Query()],
) -> object:
    return await service(request).availability(principal, channel_id, starts_at, ends_at)


@router.get("/channels/{channel_id}/slots", response_model=list[SlotCalendarResponse])
async def list_slots(
    channel_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    starts_at: Annotated[datetime, Query()],
    ends_at: Annotated[datetime, Query()],
) -> object:
    return await service(request).list_slots(
        principal, channel_id, starts_at, ends_at, CORRELATION_ID.get()
    )


@router.get(
    "/channels/{channel_id}/slots/interval-status",
    response_model=IntervalAvailabilityResponse,
)
async def interval_status(
    channel_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    starts_at: Annotated[datetime, Query()],
    ends_at: Annotated[datetime, Query()],
) -> object:
    return await service(request).interval_status(
        principal, channel_id, starts_at, ends_at, CORRELATION_ID.get()
    )


@router.post("/slots/{slot_id}/holds", status_code=201, response_model=HoldResponse)
async def create_hold(
    slot_id: UUID,
    body: HoldCreateRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).hold(
        principal, slot_id, body.holder_reference, idempotency_key, CORRELATION_ID.get()
    )


@router.post("/holds/{hold_id}/release", response_model=HoldResponse)
async def release_hold(
    hold_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).release(principal, hold_id, CORRELATION_ID.get())


@router.post("/holds/{hold_id}/reservations", status_code=201, response_model=ReservationResponse)
async def reserve(
    hold_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).reserve(principal, hold_id, idempotency_key, CORRELATION_ID.get())


@router.post("/slots/{slot_id}/blocks", status_code=201, response_model=BlockResponse)
async def block(
    slot_id: UUID,
    body: BlockCreateRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).block(
        principal, slot_id, body.reason, idempotency_key, CORRELATION_ID.get()
    )


@router.post("/blocks/{block_id}/release", response_model=BlockResponse)
async def release_block(
    block_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).release_block(principal, block_id, CORRELATION_ID.get())
