from datetime import UTC, datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ad_ops.domains.orders.entities import (
    ChannelApprovalView,
    DiscountRequestView,
    OrderView,
    PrivateObjectAccess,
    QuotationView,
    ReceiptView,
    RequirementView,
    ReviewDecision,
)
from ad_ops.domains.orders.service import CommercialService
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.entrypoints.http_app import read_bounded_body
from ad_ops.shared.errors import ApplicationError

router = APIRouter(prefix="/v1", tags=["commercial-workflow"])


class RequirementRequest(BaseModel):
    conversation_id: UUID | None = None
    requirements: dict[str, object]


class DiscountRequest(BaseModel):
    requirement_id: UUID
    requested_minor_units: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    reason: str = Field(min_length=1, max_length=2000)


class DecisionRequest(BaseModel):
    decision: ReviewDecision
    reason: str = Field(min_length=1, max_length=2000)


class ReceiptDecisionRequest(DecisionRequest):
    observed_minor_units: int | None = Field(default=None, ge=0)


class QuotationRequest(BaseModel):
    requirement_id: UUID
    plan_version_ids: list[UUID] = Field(min_length=1, max_length=50)
    discount_request_id: UUID | None = None
    expires_at: datetime


class OrderRequest(BaseModel):
    quotation_id: UUID


def service(request: Request) -> CommercialService:
    return cast(ApiServices, request.app.state.api_services).commercial


def mutate(request: Request, principal: CurrentPrincipal, csrf: str | None) -> None:
    require_csrf(request, principal, csrf)


@router.post("/campaign-requirements", status_code=201, response_model=RequirementView)
async def create_requirement(
    body: RequirementRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).create_requirement(
        principal, body.conversation_id, body.requirements
    )


@router.post("/discount-requests", status_code=201, response_model=DiscountRequestView)
async def request_discount(
    body: DiscountRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).request_discount(
        principal,
        body.requirement_id,
        body.requested_minor_units,
        body.currency,
        body.reason,
        idempotency_key,
    )


@router.post("/discount-requests/{request_id}/decision", response_model=DiscountRequestView)
async def review_discount(
    request_id: UUID,
    body: DecisionRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).review_discount(principal, request_id, body.decision, body.reason)


@router.post("/quotations", status_code=201, response_model=QuotationView)
async def create_quotation(
    body: QuotationRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).create_quotation(
        principal,
        body.requirement_id,
        tuple(body.plan_version_ids),
        body.discount_request_id,
        body.expires_at,
        idempotency_key,
    )


@router.post("/orders", status_code=201, response_model=OrderView)
async def create_order(
    body: OrderRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).create_order(principal, body.quotation_id, idempotency_key)


@router.get("/orders", response_model=list[OrderView])
async def orders(request: Request, principal: CurrentPrincipal) -> object:
    return await service(request).list_orders(principal)


@router.post("/orders/{order_id}/receipts", status_code=201, response_model=ReceiptView)
async def submit_receipt(
    order_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    content_type: Annotated[str, Header(alias="Content-Type")],
    content_length: Annotated[int | None, Header(alias="Content-Length")] = None,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    if content_length is not None and content_length > request.app.state.settings.receipt_max_bytes:
        raise ApplicationError("RECEIPT_SIZE_INVALID", "The receipt file size is invalid.", 413)
    return await service(request).submit_receipt(
        principal,
        order_id,
        content_type.split(";")[0].strip(),
        await read_bounded_body(
            request, request.app.state.settings.receipt_max_bytes, "RECEIPT_SIZE_INVALID"
        ),
        idempotency_key,
    )


@router.get("/finance/receipts", response_model=list[ReceiptView])
async def receipts(request: Request, principal: CurrentPrincipal) -> object:
    return await service(request).list_receipts(principal)


@router.post("/finance/receipts/{receipt_id}/decision", response_model=ReceiptView)
async def review_receipt(
    receipt_id: UUID,
    body: ReceiptDecisionRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).review_receipt(
        principal, receipt_id, body.decision, body.reason, body.observed_minor_units
    )


@router.get("/finance/receipts/{receipt_id}/access", response_model=PrivateObjectAccess)
async def receipt_access(receipt_id: UUID, request: Request, principal: CurrentPrincipal) -> object:
    return await service(request).receipt_access(principal, receipt_id)


@router.get("/receipt-objects/{token}", response_class=FileResponse, include_in_schema=False)
async def local_receipt_object(token: str, request: Request) -> FileResponse:
    storage = cast(ApiServices, request.app.state.api_services).local_receipts
    if storage is None:
        raise ApplicationError("RECEIPT_ACCESS_INVALID", "Receipt access is unavailable.", 404)
    path = storage.resolve(token, datetime.now(UTC))
    return FileResponse(path, filename="receipt", media_type="application/octet-stream")


@router.get("/channel-approvals", response_model=list[ChannelApprovalView])
async def approvals(request: Request, principal: CurrentPrincipal) -> object:
    return await service(request).list_approvals(principal)


@router.post("/channel-approvals/{approval_id}/decision", response_model=ChannelApprovalView)
async def decide_approval(
    approval_id: UUID,
    body: DecisionRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    mutate(request, principal, csrf)
    return await service(request).decide_approval(
        principal, approval_id, body.decision, body.reason
    )
