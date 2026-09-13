"""Tenant-scoped administration and read-only projections for channel packages."""

# mypy: disable-error-code="no-untyped-call"

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ad_ops.domains.catalog.content import normalize_query
from ad_ops.domains.catalog.persistence import (
    ChannelRecord,
    MessagingAccountRecord,
    PackageAliasRecord,
    PackageMemberRecord,
    PackageRecord,
)
from ad_ops.domains.catalog.workspace_persistence import WorkspaceRepository
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.inventory.persistence import (
    InventorySlotRecord,
    SlotClaimRecord,
    SlotHoldRecord,
)
from ad_ops.domains.inventory.rules import validate_interval
from ad_ops.infrastructure.database import SessionFactory
from ad_ops.shared.errors import ApplicationError

PackageView = dict[str, Any]


class PackageService:
    """Manage explicit packages without creating price or inventory state."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def list_packages(
        self, principal: Principal, account_id: UUID | None = None
    ) -> dict[str, object]:
        async with WorkspaceRepository(self._sessions) as repo:
            query = select(PackageRecord).where(
                PackageRecord.organization_id == principal.organization_id
            )
            if account_id is not None:
                query = query.where(PackageRecord.account_id == account_id)
            rows = list(await repo.session.scalars(query.order_by(PackageRecord.name)))
            items: list[PackageView] = []
            for row in rows:
                members = await self._members(repo, principal, row)
                if await self._can_access_all(repo, principal, Permission.CATALOG_READ, members):
                    items.append(await self._view(repo, row, members))
            repo.audit(principal, "PACKAGE_LIST_READ", principal.organization_id)
            await repo.commit()
            return {"items": items}

    async def get(self, principal: Principal, package_id: UUID) -> PackageView:
        async with WorkspaceRepository(self._sessions) as repo:
            row = await self._package(repo, principal, package_id)
            members = await self._members(repo, principal, row)
            await self._require_all(repo, principal, Permission.CATALOG_READ, members)
            result = await self._view(repo, row, members)
            repo.audit(principal, "PACKAGE_READ", row.id)
            await repo.commit()
            return result

    async def create(
        self,
        principal: Principal,
        account_id: UUID,
        name: str,
        aliases: list[str],
        channel_ids: list[UUID],
        key: str,
    ) -> PackageView:
        async with WorkspaceRepository(self._sessions) as repo:
            normalized = self._name(name)
            normalized_aliases = self._aliases(name, aliases)
            await self._active_account(repo, principal, account_id)
            channels = await self._validate_members(repo, principal, account_id, channel_ids)
            await self._require_all(repo, principal, Permission.CATALOG_MANAGE, channels)

            async def action() -> PackageView:
                row = PackageRecord(
                    organization_id=principal.organization_id,
                    account_id=account_id,
                    name=name.strip(),
                    normalized_name=normalized,
                )
                repo.session.add(row)
                await repo.session.flush()
                await self._replace(repo, row, normalized_aliases, channel_ids)
                repo.audit(principal, "PACKAGE_CREATED", row.id)
                return await self._view(repo, row, channels)

            try:
                result = await repo.command(
                    principal,
                    key,
                    [
                        "package_create",
                        str(account_id),
                        name,
                        aliases,
                        [str(x) for x in channel_ids],
                    ],
                    action,
                )
                await repo.commit()
            except IntegrityError as exc:
                raise self._integrity_error(exc) from exc
            return cast("PackageView", result)

    async def update(
        self,
        principal: Principal,
        package_id: UUID,
        name: str,
        aliases: list[str],
        channel_ids: list[UUID],
        revision: int,
        retire: bool,
        key: str,
    ) -> PackageView:
        async with WorkspaceRepository(self._sessions) as repo:
            current = await self._package(repo, principal, package_id)
            current_members = await self._members(repo, principal, current)
            await self._require_all(repo, principal, Permission.CATALOG_MANAGE, current_members)
            normalized = self._name(name)
            normalized_aliases = self._aliases(name, aliases)
            proposed_members = current_members
            if not retire:
                proposed_members = await self._validate_members(
                    repo, principal, current.account_id, channel_ids
                )
                await self._require_all(
                    repo, principal, Permission.CATALOG_MANAGE, proposed_members
                )

            async def action() -> PackageView:
                row = await self._package(repo, principal, package_id, lock=True)
                repo.check_revision(row, revision)
                if row.state == "RETIRED":
                    raise ApplicationError("PACKAGE_RETIRED", "پکیج بازنشسته شده است.", 409)
                if retire:
                    row.state = "RETIRED"
                    row.retired_at = datetime.now(UTC)
                else:
                    row.name = name.strip()
                    row.normalized_name = normalized
                    await self._replace(repo, row, normalized_aliases, channel_ids)
                row.revision += 1
                await repo.session.flush()
                repo.audit(principal, "PACKAGE_RETIRED" if retire else "PACKAGE_UPDATED", row.id)
                return await self._view(repo, row, proposed_members)

            try:
                result = await repo.command(
                    principal,
                    key,
                    [
                        "package_update",
                        str(package_id),
                        name,
                        aliases,
                        [str(x) for x in channel_ids],
                        revision,
                        retire,
                    ],
                    action,
                )
                await repo.commit()
            except IntegrityError as exc:
                raise self._integrity_error(exc) from exc
            return cast("PackageView", result)

    async def availability(
        self,
        principal: Principal,
        package_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
    ) -> dict[str, object]:
        validate_interval(starts_at, ends_at)
        async with WorkspaceRepository(self._sessions) as repo:
            package = await self._package(repo, principal, package_id)
            if package.state != "ACTIVE":
                raise ApplicationError("PACKAGE_RETIRED", "پکیج بازنشسته شده است.", 409)
            members = await self._members(repo, principal, package, active_only=True)
            if not members:
                raise ApplicationError(
                    "PACKAGE_HAS_NO_ACTIVE_MEMBERS", "پکیج کانال فعال ندارد.", 409
                )
            await self._require_all(repo, principal, Permission.INVENTORY_READ, members)
            now = datetime.now(UTC)
            channels: list[dict[str, object]] = []
            common: set[tuple[datetime, datetime]] | None = None
            for channel in members:
                available = await self._available_slots(
                    repo, principal.organization_id, channel.id, starts_at, ends_at, now
                )
                intervals = {(slot.starts_at, slot.ends_at) for slot in available}
                common = intervals if common is None else common & intervals
                channels.append(
                    {
                        "channel_id": str(channel.id),
                        "channel_name": channel.name,
                        "slots": [
                            {
                                "id": str(slot.id),
                                "starts_at": slot.starts_at.isoformat(),
                                "ends_at": slot.ends_at.isoformat(),
                            }
                            for slot in available
                        ],
                    }
                )
            repo.audit(principal, "PACKAGE_AVAILABILITY_READ", package.id)
            await repo.commit()
            return {
                "package_id": str(package.id),
                "channels": channels,
                "common_slots": [
                    {"starts_at": start.isoformat(), "ends_at": end.isoformat()}
                    for start, end in sorted(common or set())
                ],
            }

    @staticmethod
    def _name(value: str) -> str:
        normalized = normalize_query(value)
        if not normalized or len(normalized) > 160:
            raise ApplicationError("INVALID_PACKAGE_NAME", "نام پکیج معتبر نیست.", 422)
        return normalized

    def _aliases(self, name: str, aliases: Sequence[str]) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for value in (name, *aliases):
            normalized = self._name(value)
            if normalized in seen:
                continue
            seen.add(normalized)
            result.append((value.strip(), normalized))
        return result

    async def _package(
        self,
        repo: WorkspaceRepository,
        principal: Principal,
        package_id: UUID,
        *,
        lock: bool = False,
    ) -> PackageRecord:
        query = select(PackageRecord).where(
            PackageRecord.id == package_id,
            PackageRecord.organization_id == principal.organization_id,
        )
        if lock:
            query = query.with_for_update()
        row = await repo.session.scalar(query)
        if row is None:
            raise ApplicationError("PACKAGE_NOT_FOUND", "پکیج پیدا نشد.", 404)
        return row

    async def _active_account(
        self, repo: WorkspaceRepository, principal: Principal, account_id: UUID
    ) -> MessagingAccountRecord:
        account = await repo.session.scalar(
            select(MessagingAccountRecord).where(
                MessagingAccountRecord.id == account_id,
                MessagingAccountRecord.organization_id == principal.organization_id,
                MessagingAccountRecord.state == "ACTIVE",
            )
        )
        if account is None:
            raise ApplicationError(
                "PACKAGE_ACCOUNT_NOT_ACTIVE", "حساب فعال پیام‌رسان پیدا نشد.", 409
            )
        return account

    async def _validate_members(
        self,
        repo: WorkspaceRepository,
        principal: Principal,
        account_id: UUID,
        channel_ids: list[UUID],
    ) -> list[ChannelRecord]:
        if not channel_ids or len(channel_ids) != len(set(channel_ids)):
            raise ApplicationError(
                "INVALID_PACKAGE_MEMBERS", "پکیج باید حداقل یک کانال یکتا داشته باشد.", 422
            )
        rows = list(
            await repo.session.scalars(
                select(ChannelRecord).where(
                    ChannelRecord.organization_id == principal.organization_id,
                    ChannelRecord.account_id == account_id,
                    ChannelRecord.id.in_(channel_ids),
                    ChannelRecord.state == "ACTIVE",
                )
            )
        )
        by_id = {row.id: row for row in rows}
        if len(by_id) != len(channel_ids):
            raise ApplicationError(
                "INVALID_PACKAGE_MEMBERS",
                "کانال‌های پکیج باید فعال و متعلق به همان حساب باشند.",
                422,
            )
        return [by_id[channel_id] for channel_id in channel_ids]

    async def _can_access_all(
        self,
        repo: WorkspaceRepository,
        principal: Principal,
        permission: Permission,
        channels: Sequence[ChannelRecord],
    ) -> bool:
        for channel in channels:
            if not await repo.has_permission(
                principal.organization_id, principal.user_id, permission, channel.id
            ):
                return False
        return True

    async def _require_all(
        self,
        repo: WorkspaceRepository,
        principal: Principal,
        permission: Permission,
        channels: Sequence[ChannelRecord],
    ) -> None:
        for channel in channels:
            await repo.require(principal, permission, channel.id)

    async def _replace(
        self,
        repo: WorkspaceRepository,
        package: PackageRecord,
        aliases: Sequence[tuple[str, str]],
        channel_ids: Sequence[UUID],
    ) -> None:
        await repo.session.execute(
            delete(PackageAliasRecord).where(PackageAliasRecord.package_id == package.id)
        )
        await repo.session.execute(
            delete(PackageMemberRecord).where(PackageMemberRecord.package_id == package.id)
        )
        repo.session.add_all(
            [
                PackageAliasRecord(
                    organization_id=package.organization_id,
                    account_id=package.account_id,
                    package_id=package.id,
                    alias=value,
                    normalized_alias=normalized,
                )
                for value, normalized in aliases
            ]
        )
        repo.session.add_all(
            [
                PackageMemberRecord(
                    package_id=package.id,
                    channel_id=channel_id,
                    organization_id=package.organization_id,
                    account_id=package.account_id,
                    position=index,
                )
                for index, channel_id in enumerate(channel_ids)
            ]
        )
        await repo.session.flush()

    async def _members(
        self,
        repo: WorkspaceRepository,
        principal: Principal,
        package: PackageRecord,
        *,
        active_only: bool = False,
    ) -> list[ChannelRecord]:
        query = (
            select(ChannelRecord)
            .join(PackageMemberRecord, PackageMemberRecord.channel_id == ChannelRecord.id)
            .where(
                PackageMemberRecord.package_id == package.id,
                PackageMemberRecord.organization_id == principal.organization_id,
                PackageMemberRecord.account_id == package.account_id,
                ChannelRecord.organization_id == principal.organization_id,
                ChannelRecord.account_id == package.account_id,
            )
            .order_by(PackageMemberRecord.position)
        )
        if active_only:
            query = query.where(ChannelRecord.state == "ACTIVE")
        return list(await repo.session.scalars(query))

    async def _view(
        self,
        repo: WorkspaceRepository,
        package: PackageRecord,
        members: Sequence[ChannelRecord],
    ) -> PackageView:
        aliases = list(
            await repo.session.scalars(
                select(PackageAliasRecord.alias)
                .where(
                    PackageAliasRecord.package_id == package.id,
                    PackageAliasRecord.organization_id == package.organization_id,
                    PackageAliasRecord.account_id == package.account_id,
                    PackageAliasRecord.normalized_alias != package.normalized_name,
                )
                .order_by(PackageAliasRecord.alias)
            )
        )
        return {
            "id": str(package.id),
            "account_id": str(package.account_id),
            "name": package.name,
            "aliases": aliases,
            "state": package.state,
            "revision": package.revision,
            "channels": [
                {
                    "id": str(channel.id),
                    "name": channel.name,
                    "username": channel.telegram_username,
                }
                for channel in members
            ],
        }

    async def _available_slots(
        self,
        repo: WorkspaceRepository,
        organization_id: UUID,
        channel_id: UUID,
        starts_at: datetime,
        ends_at: datetime,
        now: datetime,
    ) -> list[InventorySlotRecord]:
        rows = list(
            await repo.session.scalars(
                select(InventorySlotRecord)
                .where(
                    InventorySlotRecord.organization_id == organization_id,
                    InventorySlotRecord.channel_id == channel_id,
                    InventorySlotRecord.state == "OPEN",
                    InventorySlotRecord.starts_at >= starts_at,
                    InventorySlotRecord.ends_at <= ends_at,
                )
                .order_by(InventorySlotRecord.starts_at)
            )
        )
        result: list[InventorySlotRecord] = []
        for slot in rows:
            claim = await repo.session.get(SlotClaimRecord, slot.id)
            available = claim is None
            if claim is not None and claim.claim_type == "HOLD":
                hold = await repo.session.get(SlotHoldRecord, claim.claim_id)
                available = hold is not None and hold.state == "ACTIVE" and hold.expires_at <= now
            if available:
                result.append(slot)
        return result

    @staticmethod
    def _integrity_error(exc: IntegrityError) -> ApplicationError:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
        if "normalized_alias" in constraint:
            return ApplicationError(
                "PACKAGE_ALIAS_CONFLICT", "این نام یا نام جایگزین قبلاً استفاده شده است.", 409
            )
        if "normalized_name" in constraint:
            return ApplicationError(
                "PACKAGE_NAME_CONFLICT", "پکیجی با این نام قبلاً ثبت شده است.", 409
            )
        return ApplicationError(
            "PACKAGE_CONSTRAINT_VIOLATION", "اطلاعات پکیج با داده‌های موجود سازگار نیست.", 409
        )
