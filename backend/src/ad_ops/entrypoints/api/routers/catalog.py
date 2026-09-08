# mypy: disable-error-code="no-untyped-def"
from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from ad_ops.domains.catalog.content import toman_to_rial
from ad_ops.domains.catalog.entities import (
    Constraint,
    DraftData,
    PlanHistory,
    PlanVersionView,
    Rule,
    RuleOperator,
)
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.infrastructure.logging import CORRELATION_ID

router = APIRouter(prefix="/v1", tags=["catalog"])


class RuleBody(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    operator: RuleOperator
    values: list[str] = Field(min_length=1, max_length=50)


class ConstraintBody(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=500)
    unit: str | None = Field(default=None, max_length=32)


class DraftBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    price_minor_units: int | None = Field(default=None, ge=0, le=2**63 - 1)
    price_toman: str | None = None
    currency: str = Field(min_length=3, max_length=3)
    valid_from: datetime
    valid_to: datetime | None = None
    eligibility_rules: list[RuleBody] = Field(default_factory=list, max_length=100)
    content_constraints: list[ConstraintBody] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def money(self):
        if self.price_toman is not None:
            if self.currency != "IRR" or self.price_minor_units is not None:
                raise ValueError("???? ????? ??? ?? IRR ? ???? ???? ???? ??????? ??????.")
            self.price_minor_units = toman_to_rial(self.price_toman)
        if self.price_minor_units is None:
            raise ValueError("???? ?????? ???.")
        return self

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value: str) -> str:
        if not value.isascii() or not value.isalpha():
            raise ValueError("currency must contain three ASCII letters")
        return value.upper()

    def domain(self) -> DraftData:
        assert self.price_minor_units is not None
        return DraftData(
            self.name,
            self.description,
            self.price_minor_units,
            self.currency,
            self.valid_from,
            self.valid_to,
            tuple(Rule(x.key, x.operator, tuple(x.values)) for x in self.eligibility_rules),
            tuple(Constraint(x.key, x.value, x.unit) for x in self.content_constraints),
        )


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class ChannelBody(NameBody):
    account_id: UUID


class ChannelUpdateBody(BaseModel):
    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    retire: bool = False


class CreatePlanBody(DraftBody):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class RevisionBody(BaseModel):
    expected_revision: int = Field(ge=1)


class DraftUpdateBody(DraftBody):
    expected_revision: int = Field(ge=1)


class AccountResponse(BaseModel):
    id: UUID
    name: str
    platform: str
    state: str
    revision: int


class ChannelResponse(BaseModel):
    id: UUID
    account_id: UUID
    name: str
    state: str
    revision: int


class PlanVersionResponse(BaseModel):
    id: UUID
    plan_id: UUID
    channel_id: UUID
    code: str
    version_number: int
    revision: int
    state: str
    name: str
    description: str | None
    price_minor_units: int
    currency: str
    valid_from: datetime
    valid_to: datetime | None
    eligibility_rules: list[RuleBody]
    content_constraints: list[ConstraintBody]
    published_at: datetime | None


class PlanHistoryResponse(BaseModel):
    plan_id: UUID
    channel_id: UUID
    code: str
    state: str
    revision: int
    versions: list[PlanVersionResponse]


def service(request: Request):
    return cast(ApiServices, request.app.state.api_services).catalog


def version_json(item: PlanVersionView) -> dict[str, object]:
    return {
        "id": item.id,
        "plan_id": item.plan_id,
        "channel_id": item.channel_id,
        "code": item.code,
        "version_number": item.version_number,
        "revision": item.revision,
        "state": item.state,
        "name": item.data.name,
        "description": item.data.description,
        "price_minor_units": item.data.price_minor_units,
        "currency": item.data.currency,
        "valid_from": item.data.valid_from,
        "valid_to": item.data.valid_to,
        "eligibility_rules": item.data.eligibility_rules,
        "content_constraints": item.data.content_constraints,
        "published_at": item.published_at,
    }


@router.post("/accounts", status_code=201, response_model=AccountResponse)
async def create_account(
    body: NameBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).create_account(principal, body.name, CORRELATION_ID.get())


@router.post("/channels", status_code=201, response_model=ChannelResponse)
async def create_channel(
    body: ChannelBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).create_channel(
        principal, body.account_id, body.name, CORRELATION_ID.get()
    )


@router.patch("/channels/{channel_id}", response_model=ChannelResponse)
async def update_channel(
    channel_id: UUID,
    body: ChannelUpdateBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).update_channel(
        principal,
        channel_id,
        name=body.name,
        retire=body.retire,
        expected_revision=body.expected_revision,
        correlation_id=CORRELATION_ID.get(),
    )


@router.post("/channels/{channel_id}/plans", status_code=201, response_model=PlanVersionResponse)
async def create_plan(
    channel_id: UUID,
    body: CreatePlanBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    result = await service(request).create_plan(
        principal, channel_id, body.code, body.domain(), CORRELATION_ID.get()
    )
    return version_json(result)


@router.post("/plans/{plan_id}/versions", status_code=201, response_model=PlanVersionResponse)
async def create_version(
    plan_id: UUID,
    body: RevisionBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return version_json(
        await service(request).create_draft_version(
            principal, plan_id, body.expected_revision, CORRELATION_ID.get()
        )
    )


@router.patch("/plan-versions/{version_id}", response_model=PlanVersionResponse)
async def update_version(
    version_id: UUID,
    body: DraftUpdateBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return version_json(
        await service(request).update_draft(
            principal, version_id, body.expected_revision, body.domain(), CORRELATION_ID.get()
        )
    )


@router.post("/plan-versions/{version_id}/publish", response_model=PlanVersionResponse)
async def publish(
    version_id: UUID,
    body: RevisionBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return version_json(
        await service(request).publish(
            principal, version_id, body.expected_revision, CORRELATION_ID.get()
        )
    )


@router.post("/plans/{plan_id}/retire", response_model=PlanHistoryResponse)
async def retire(
    plan_id: UUID,
    body: RevisionBody,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).retire(
        principal, plan_id, body.expected_revision, CORRELATION_ID.get()
    )


@router.get("/channels/{channel_id}/plans/current", response_model=list[PlanVersionResponse])
async def current(
    channel_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    at: Annotated[datetime, Query()],
):
    return [version_json(x) for x in await service(request).current(principal, channel_id, at)]


@router.get("/plans/{plan_id}/history", response_model=PlanHistoryResponse)
async def history(plan_id: UUID, request: Request, principal: CurrentPrincipal):
    result: PlanHistory = await service(request).history(principal, plan_id)
    return {
        "plan_id": result.plan_id,
        "channel_id": result.channel_id,
        "code": result.code,
        "state": result.state,
        "revision": result.revision,
        "versions": [version_json(x) for x in result.versions],
    }
