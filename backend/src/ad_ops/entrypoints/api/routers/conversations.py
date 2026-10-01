from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, Field

from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.conversations.service import InboxService, ReplyService
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.infrastructure.logging import CORRELATION_ID

router = APIRouter(prefix="/v1/conversations", tags=["conversations"])


class ReplyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class ReplyResponse(BaseModel):
    attempt_id: UUID
    state: str
    external_message_id: int | None
    failure_code: str | None
    requires_human: bool


def service(request: Request) -> ReplyService:
    return cast(ApiServices, request.app.state.api_services).replies


def inbox(request: Request) -> InboxService:
    return cast(ApiServices, request.app.state.api_services).inbox


class CustomerResponse(BaseModel):
    id: UUID
    display_name: str | None
    external_user_id: int | None


class AssignmentResponse(BaseModel):
    user_id: UUID
    display_name: str


class ConversationResponse(BaseModel):
    id: UUID
    customer: CustomerResponse | None
    mode: ConversationMode
    version: int
    assignment: AssignmentResponse | None
    unread: bool
    last_message_preview: str | None
    updated_at: datetime


class ConversationPageResponse(BaseModel):
    items: list[ConversationResponse]
    next_cursor: UUID | None


class MessageResponse(BaseModel):
    id: UUID
    direction: str
    revision: int
    text: str | None
    content_type: str
    occurred_at: datetime
    deleted_at: datetime | None


class NoteResponse(BaseModel):
    id: UUID
    author_user_id: UUID
    body: str
    allow_in_model_context: bool
    created_at: datetime


class AiDraftResponse(BaseModel):
    id: UUID
    text: str
    state: str
    created_at: datetime
    provider: str | None
    model: str | None
    response_category: str | None
    safe_error_code: str | None
    intent_category: str
    policy_reason_codes: list[str]
    evidence_references: list[dict[str, str]]


class SalesStateResponse(BaseModel):
    phase: str
    customer_has_business_intent: bool
    sales_stage: str
    intent: str | None
    requirements: dict[str, object]
    state: dict[str, object]
    version: int


class ConversationDetailResponse(BaseModel):
    summary: ConversationResponse
    messages: list[MessageResponse]
    notes: list[NoteResponse]
    ai_drafts: list[AiDraftResponse]
    sales_state: SalesStateResponse
    next_cursor: UUID | None


class AssignmentRequest(BaseModel):
    user_id: UUID | None


class ModeRequest(BaseModel):
    mode: ConversationMode


class NoteRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    allow_in_model_context: bool = False


class TransitionResponse(BaseModel):
    conversation_id: UUID
    mode: ConversationMode
    version: int
    cancelled_ai_responses: int


class CreativeReviewRequest(BaseModel):
    approved: bool


class CreativeReviewResponse(BaseModel):
    conversation_id: UUID
    state: str
    duplicate: bool = False


@router.get("", response_model=ConversationPageResponse)
async def list_conversations(
    request: Request,
    principal: CurrentPrincipal,
    assignment: str = Query(default="mine", pattern="^(mine|unassigned|all)$"),
    mode: ConversationMode | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    cursor: UUID | None = None,
) -> object:
    return await inbox(request).list(
        principal, assignment=assignment, mode=mode, limit=limit, cursor=cursor
    )


@router.get("/customers/{customer_id}", response_model=CustomerResponse)
async def customer(customer_id: UUID, request: Request, principal: CurrentPrincipal) -> object:
    return await inbox(request).customer(principal, customer_id, CORRELATION_ID.get())


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
async def conversation_detail(
    conversation_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: UUID | None = None,
) -> object:
    return await inbox(request).detail(
        principal,
        conversation_id,
        limit=limit,
        cursor=cursor,
        correlation_id=CORRELATION_ID.get(),
    )


@router.put("/{conversation_id}/assignment", response_model=ConversationResponse)
async def assign_conversation(
    conversation_id: UUID,
    body: AssignmentRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await inbox(request).assign(
        principal, conversation_id, body.user_id, CORRELATION_ID.get()
    )


@router.post("/{conversation_id}/read", status_code=204)
async def mark_conversation_read(
    conversation_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Response:
    require_csrf(request, principal, csrf)
    await inbox(request).mark_read(principal, conversation_id)
    return Response(status_code=204)


@router.post("/{conversation_id}/notes", status_code=201, response_model=NoteResponse)
async def add_note(
    conversation_id: UUID,
    body: NoteRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await inbox(request).add_note(
        principal,
        conversation_id,
        body.body,
        body.allow_in_model_context,
        CORRELATION_ID.get(),
    )


@router.put("/{conversation_id}/mode", response_model=TransitionResponse)
async def change_mode(
    conversation_id: UUID,
    body: ModeRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await inbox(request).transition(
        principal, conversation_id, body.mode, CORRELATION_ID.get()
    )


@router.post("/{conversation_id}/takeover", response_model=TransitionResponse)
async def takeover(
    conversation_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await inbox(request).takeover(principal, conversation_id, CORRELATION_ID.get())


@router.post("/{conversation_id}/release", response_model=TransitionResponse)
async def release(
    conversation_id: UUID,
    body: ModeRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await inbox(request).release(principal, conversation_id, body.mode, CORRELATION_ID.get())


@router.post("/{conversation_id}/creative-review", response_model=CreativeReviewResponse)
async def resolve_creative_review(
    conversation_id: UUID,
    body: CreativeReviewRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await cast(ApiServices, request.app.state.api_services).creative_gate_reviews.resolve(
        principal, conversation_id, approved=body.approved, correlation_id=CORRELATION_ID.get()
    )


@router.post("/{conversation_id}/replies", response_model=ReplyResponse)
async def send_reply(
    conversation_id: UUID,
    body: ReplyRequest,
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> object:
    require_csrf(request, principal, csrf)
    return await service(request).send_text(
        principal,
        conversation_id,
        body.text,
        idempotency_key,
        CORRELATION_ID.get(),
    )
