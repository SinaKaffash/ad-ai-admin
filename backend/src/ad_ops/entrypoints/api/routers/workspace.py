"""Catalog workspace HTTP endpoints; all authorization is in application services."""

from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ad_ops.domains.ai_runtime.knowledge import PublishedKnowledgeReader
from ad_ops.domains.ai_runtime.preview import PreviewInput, preview_answer
from ad_ops.domains.ai_runtime.provider import ProviderConfig
from ad_ops.domains.catalog.content import ContentCreate, ContentEdit, PublishCommand
from ad_ops.domains.catalog.packages import PackageService
from ad_ops.entrypoints.api.routers.catalog import RevisionBody
from ad_ops.entrypoints.api.routers.identity import CurrentPrincipal, require_csrf
from ad_ops.infrastructure.ai_provider import build_ai_provider

router = APIRouter(prefix="/v1", tags=["workspace"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=160)]
Csrf = Annotated[str | None, Header(alias="X-CSRF-Token")]


def service(request: Request):
    return request.app.state.api_services.workspace


class CatalogImportPreviewBody(BaseModel):
    account_id: UUID
    workbook_base64: str = Field(min_length=4, max_length=14_000_000)


class CatalogImportCommitBody(CatalogImportPreviewBody):
    filename: str = Field(default="telegram_channels_catalog.xlsx", min_length=1, max_length=255)
    digest: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")


def importer(request: Request):
    value = request.app.state.api_services.catalog_import
    assert value is not None
    return value


def packages(request: Request) -> PackageService:
    value = request.app.state.api_services.packages
    assert value is not None
    return cast("PackageService", value)


class PackageCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    account_id: UUID
    name: str = Field(min_length=1, max_length=160)
    aliases: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=20
    )
    channel_ids: list[UUID] = Field(min_length=1, max_length=20)


class PackageUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=160)
    aliases: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=20
    )
    channel_ids: list[UUID] = Field(default_factory=list, max_length=20)
    retire: bool = False


class PackageChannelResponse(BaseModel):
    id: UUID
    name: str
    username: str | None


class PackageResponse(BaseModel):
    id: UUID
    account_id: UUID
    name: str
    aliases: list[str]
    state: str
    revision: int
    channels: list[PackageChannelResponse]


class PackageListResponse(BaseModel):
    items: list[PackageResponse]


class PackageSlotResponse(BaseModel):
    id: UUID
    starts_at: datetime
    ends_at: datetime


class PackageAvailabilityChannelResponse(BaseModel):
    channel_id: UUID
    channel_name: str
    slots: list[PackageSlotResponse]


class CommonSlotResponse(BaseModel):
    starts_at: datetime
    ends_at: datetime


class PackageAvailabilityResponse(BaseModel):
    package_id: UUID
    channels: list[PackageAvailabilityChannelResponse]
    common_slots: list[CommonSlotResponse]


@router.get("/workspace/permissions")
async def permissions(request: Request, principal: CurrentPrincipal):
    return await service(request).read("capabilities", principal)


@router.get("/workspace/overview")
async def overview(request: Request, principal: CurrentPrincipal):
    return await service(request).read("overview", principal)


@router.post("/workspace/catalog-import/preview")
async def catalog_import_preview(
    body: CatalogImportPreviewBody, request: Request, principal: CurrentPrincipal, csrf: Csrf = None
):
    require_csrf(request, principal, csrf)
    from ad_ops.domains.catalog.importer import decode_workbook

    return await importer(request).preview(
        principal, body.account_id, decode_workbook(body.workbook_base64)
    )


@router.post("/workspace/catalog-import/commit")
async def catalog_import_commit(
    body: CatalogImportCommitBody,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    from ad_ops.domains.catalog.importer import decode_workbook

    return await importer(request).commit(
        principal,
        body.account_id,
        body.filename,
        decode_workbook(body.workbook_base64),
        body.digest,
    )


@router.get("/workspace/catalog-search")
async def catalog_search(
    request: Request,
    principal: CurrentPrincipal,
    account_id: UUID,
    query: str = Query(min_length=1, max_length=500),
    channel_id: UUID | None = None,
):
    """Customer-safe, published catalog facts for the manager dashboard."""
    from ad_ops.domains.catalog.workspace_persistence import WorkspaceRepository
    from ad_ops.domains.identity.permissions import Permission

    async with WorkspaceRepository(service(request).sessions) as repository:
        await repository.require(principal, Permission.CATALOG_READ, channel_id)
    facts = await PublishedKnowledgeReader(service(request).sessions).retrieve(
        principal.organization_id, account_id, query, channel_id
    )
    return {
        "items": [
            {
                "id": fact.id,
                "channel_id": str(fact.channel_id) if fact.channel_id else None,
                "title": fact.title,
                "text": fact.text,
                "kind": fact.kind,
            }
            for fact in facts
        ]
    }


@router.get("/accounts")
async def accounts(
    request: Request,
    principal: CurrentPrincipal,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    return await service(request).read("accounts", principal, offset=offset, limit=limit)


@router.get("/channels")
async def channels(
    request: Request,
    principal: CurrentPrincipal,
    search: str = Query("", max_length=160),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    return await service(request).read(
        "channels", principal, search=search, offset=offset, limit=limit
    )


@router.get("/packages", response_model=PackageListResponse)
async def package_list(
    request: Request, principal: CurrentPrincipal, account_id: UUID | None = None
):
    return await packages(request).list_packages(principal, account_id)


@router.post("/packages", status_code=201, response_model=PackageResponse)
async def package_create(
    body: PackageCreateBody,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await packages(request).create(
        principal, body.account_id, body.name, body.aliases, body.channel_ids, key
    )


@router.get("/packages/{package_id}", response_model=PackageResponse)
async def package_get(package_id: UUID, request: Request, principal: CurrentPrincipal):
    return await packages(request).get(principal, package_id)


@router.put("/packages/{package_id}", response_model=PackageResponse)
async def package_update(
    package_id: UUID,
    body: PackageUpdateBody,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await packages(request).update(
        principal,
        package_id,
        body.name,
        body.aliases,
        body.channel_ids,
        body.expected_revision,
        body.retire,
        key,
    )


@router.get("/packages/{package_id}/availability", response_model=PackageAvailabilityResponse)
async def package_availability(
    package_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    starts_at: datetime,
    ends_at: datetime,
):
    return await packages(request).availability(principal, package_id, starts_at, ends_at)


@router.get("/channels/{channel_id}")
async def channel(channel_id: UUID, request: Request, principal: CurrentPrincipal):
    return await service(request).read("channel", principal, channel_id=channel_id)


@router.get("/channels/{channel_id}/plans")
async def plans(
    channel_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    return await service(request).read(
        "plans", principal, channel_id=channel_id, offset=offset, limit=limit
    )


@router.get("/knowledge")
async def knowledge(
    request: Request,
    principal: CurrentPrincipal,
    channel_id: UUID | None = None,
    kind: str | None = Query(None, pattern="^(PROFILE|FAQ|POLICY)$"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    return await service(request).read(
        "content_list", principal, channel_id=channel_id, kind=kind, offset=offset, limit=limit
    )


@router.post("/knowledge", status_code=201)
async def create(
    body: ContentCreate, request: Request, principal: CurrentPrincipal, csrf: Csrf = None
):
    require_csrf(request, principal, csrf)
    return await service(request).write("create_content", principal, body=body)


@router.put("/knowledge/{content_id}/draft")
async def edit(
    content_id: UUID,
    body: ContentEdit,
    request: Request,
    principal: CurrentPrincipal,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).write("edit_content", principal, content_id=content_id, body=body)


@router.get("/knowledge/{content_id}/preview")
async def preview(content_id: UUID, request: Request, principal: CurrentPrincipal):
    return await service(request).read("preview_content", principal, content_id=content_id)


@router.post("/knowledge/{content_id}/publish")
async def publish(
    content_id: UUID,
    body: PublishCommand,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).write(
        "publish_content", principal, key=key, content_id=content_id, body=body
    )


@router.post("/knowledge/{content_id}/archive")
async def archive(
    content_id: UUID,
    body: RevisionBody,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).write(
        "archive_content",
        principal,
        key=key,
        content_id=content_id,
        revision=body.expected_revision,
    )


@router.post("/plan-versions/{version_id}/replace-current")
async def replace(
    version_id: UUID,
    body: RevisionBody,
    request: Request,
    principal: CurrentPrincipal,
    key: Key,
    csrf: Csrf = None,
):
    require_csrf(request, principal, csrf)
    return await service(request).write(
        "replace_plan", principal, key=key, version_id=version_id, revision=body.expected_revision
    )


@router.post("/workspace/ai-preview")
async def ai_preview(
    body: PreviewInput, request: Request, principal: CurrentPrincipal, csrf: Csrf = None
):
    require_csrf(request, principal, csrf)
    settings = request.app.state.settings
    return await preview_answer(
        service(request).sessions,
        build_ai_provider(settings),
        ProviderConfig(
            provider=settings.ai_provider,
            model=settings.ai_model,
            config_version="published-catalog-v1",
        ),
        principal,
        body,
    )
