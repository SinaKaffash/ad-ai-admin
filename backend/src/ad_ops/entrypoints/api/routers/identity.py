from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, Security, status
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, EmailStr, Field, SecretStr, field_validator

from ad_ops.domains.audit.entities import AuditEventView
from ad_ops.domains.identity.entities import Principal, RoleGrant, RoleView
from ad_ops.domains.identity.permissions import Permission, ResourceType, RoleCode
from ad_ops.entrypoints.api.services import ApiServices
from ad_ops.infrastructure.config import Settings
from ad_ops.infrastructure.logging import CORRELATION_ID

session_cookie_scheme = APIKeyCookie(name="ad_ops_session", auto_error=False)


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


router = APIRouter(
    prefix="/v1",
    tags=["identity"],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication failed"},
        403: {"model": ErrorResponse, "description": "Authorization failed"},
    },
)


class LoginRequest(BaseModel):
    organization_slug: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9-]+$")
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)


class PrincipalResponse(BaseModel):
    user_id: UUID
    organization_id: UUID
    organization_slug: str
    organization_name: str
    email: EmailStr
    display_name: str
    session_expires_at: datetime

    @classmethod
    def from_principal(cls, principal: Principal) -> "PrincipalResponse":
        return cls(
            user_id=principal.user_id,
            organization_id=principal.organization_id,
            organization_slug=principal.organization_slug,
            organization_name=principal.organization_name,
            email=principal.email,
            display_name=principal.display_name,
            session_expires_at=principal.expires_at,
        )


class OrganizationResponse(BaseModel):
    id: UUID
    slug: str
    name: str


class RoleResponse(BaseModel):
    code: str
    name: str
    description: str
    permissions: tuple[str, ...]

    @classmethod
    def from_view(cls, role: RoleView) -> "RoleResponse":
        return cls(
            code=role.code,
            name=role.name,
            description=role.description,
            permissions=role.permissions,
        )


class CreateUserRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=160)
    password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("display_name")
    @classmethod
    def display_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("display name must not be blank")
        return value


class UserCreatedResponse(BaseModel):
    id: UUID


class GrantRoleRequest(BaseModel):
    user_id: UUID
    role_code: RoleCode


class RoleGrantResponse(BaseModel):
    id: UUID
    user_id: UUID
    role_code: str
    resource_type: ResourceType | None
    resource_id: UUID | None
    created_at: datetime

    @classmethod
    def from_grant(cls, grant: RoleGrant) -> "RoleGrantResponse":
        return cls(
            id=grant.id,
            user_id=grant.user_id,
            role_code=grant.role_code,
            resource_type=grant.resource_type,
            resource_id=grant.resource_id,
            created_at=grant.created_at,
        )


class AuditEventResponse(BaseModel):
    id: UUID
    event_type: str
    outcome: str
    actor_user_id: UUID | None
    target_type: str | None
    target_id: UUID | None
    correlation_id: str | None
    details: dict[str, object]
    occurred_at: datetime

    @classmethod
    def from_view(cls, event: AuditEventView) -> "AuditEventResponse":
        return cls(
            id=event.id,
            event_type=event.event_type,
            outcome=event.outcome,
            actor_user_id=event.actor_user_id,
            target_type=event.target_type,
            target_id=event.target_id,
            correlation_id=event.correlation_id,
            details=event.details,
            occurred_at=event.occurred_at,
        )


def services(request: Request) -> ApiServices:
    return cast(ApiServices, request.app.state.api_services)


async def current_principal(
    request: Request,
    session_token: Annotated[str | None, Security(session_cookie_scheme)] = None,
) -> Principal:
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie_name, session_token)
    return await services(request).authentication.authenticate(token)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require_csrf(
    request: Request,
    principal: Principal,
    csrf_header: str | None,
) -> None:
    settings: Settings = request.app.state.settings
    csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
    if not csrf_header or csrf_cookie != csrf_header:
        services(request).authentication.require_csrf(principal, None)
    services(request).authentication.require_csrf(principal, csrf_header)


@router.post(
    "/auth/login",
    response_model=PrincipalResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def login(payload: LoginRequest, request: Request, response: Response) -> PrincipalResponse:
    client_ip = request.client.host if request.client else None
    result = await services(request).authentication.login(
        organization_slug=payload.organization_slug,
        email=str(payload.email),
        password=payload.password.get_secret_value(),
        correlation_id=CORRELATION_ID.get(),
        client_ip=client_ip,
        user_agent=request.headers.get("user-agent"),
    )
    settings: Settings = request.app.state.settings
    max_age = settings.session_ttl_seconds
    response.set_cookie(
        settings.session_cookie_name,
        result.tokens.session_token,
        max_age=max_age,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="strict",
        path="/",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        result.tokens.csrf_token,
        max_age=max_age,
        secure=settings.session_cookie_secure,
        httponly=False,
        samesite="strict",
        path="/",
    )
    return PrincipalResponse.from_principal(result.principal)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> None:
    require_csrf(request, principal, csrf_token)
    await services(request).authentication.logout(principal, CORRELATION_ID.get())
    settings: Settings = request.app.state.settings
    response.delete_cookie(settings.session_cookie_name, path="/")
    response.delete_cookie(settings.csrf_cookie_name, path="/")


@router.get("/auth/me", response_model=PrincipalResponse)
async def me(principal: CurrentPrincipal) -> PrincipalResponse:
    return PrincipalResponse.from_principal(principal)


@router.get("/organizations/current", response_model=OrganizationResponse)
async def current_organization(
    request: Request, principal: CurrentPrincipal
) -> OrganizationResponse:
    await services(request).authorization.require(principal, Permission.ORGANIZATION_READ)
    return OrganizationResponse(
        id=principal.organization_id,
        slug=principal.organization_slug,
        name=principal.organization_name,
    )


@router.get("/identity/roles", response_model=list[RoleResponse])
async def list_roles(request: Request, principal: CurrentPrincipal) -> list[RoleResponse]:
    roles = await services(request).identity_administration.list_roles(principal)
    return [RoleResponse.from_view(role) for role in roles]


@router.post(
    "/identity/users",
    response_model=UserCreatedResponse,
    status_code=201,
    responses={409: {"model": ErrorResponse}},
)
async def create_user(
    payload: CreateUserRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> UserCreatedResponse:
    require_csrf(request, principal, csrf_token)
    user_id = await services(request).identity_administration.create_user(
        principal,
        email=str(payload.email),
        display_name=payload.display_name,
        password=payload.password.get_secret_value(),
        correlation_id=CORRELATION_ID.get(),
    )
    return UserCreatedResponse(id=user_id)


@router.post("/identity/role-assignments", response_model=RoleGrantResponse, status_code=201)
async def grant_role(
    payload: GrantRoleRequest,
    request: Request,
    principal: CurrentPrincipal,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> RoleGrantResponse:
    require_csrf(request, principal, csrf_token)
    grant = await services(request).identity_administration.grant_role(
        principal,
        user_id=payload.user_id,
        role_code=payload.role_code.value,
        resource_type=None,
        resource_id=None,
        correlation_id=CORRELATION_ID.get(),
    )
    return RoleGrantResponse.from_grant(grant)


@router.get("/audit/events", response_model=list[AuditEventResponse])
async def list_audit_events(
    request: Request,
    principal: CurrentPrincipal,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: datetime | None = None,
) -> list[AuditEventResponse]:
    events = await services(request).audit_query.list_events(
        principal,
        limit=limit,
        before=before,
        correlation_id=CORRELATION_ID.get(),
    )
    return [AuditEventResponse.from_view(event) for event in events]
