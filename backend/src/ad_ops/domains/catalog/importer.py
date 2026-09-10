# ruff: noqa: E501
# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,assignment,import-untyped,attr-defined,operator"
"""Validated, transactional import of the supplied Telegram advertising catalog."""

import base64
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from openpyxl import load_workbook
from sqlalchemy import select

from ad_ops.domains.catalog.persistence import (
    AdvertisingPlanRecord,
    CatalogImportRecord,
    ChannelRecord,
    MessagingAccountRecord,
    PlanVersionRecord,
)
from ad_ops.domains.catalog.workspace_persistence import WorkspaceRepository
from ad_ops.domains.identity.permissions import Permission
from ad_ops.shared.errors import ApplicationError


@dataclass(frozen=True, slots=True)
class ImportedChannel:
    source_id: str
    name: str
    category: str
    username: str
    url: str
    subscribers: int | None
    average_views: int | None
    source_page: int | None


@dataclass(frozen=True, slots=True)
class ImportedPlan:
    channel_source_id: str
    placement: str
    regular_price: int | None
    festival_price: int | None
    final_price: int


@dataclass(frozen=True, slots=True)
class CatalogWorkbook:
    channels: tuple[ImportedChannel, ...]
    plans: tuple[ImportedPlan, ...]
    digest: str


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _integer(value: Any, label: str, row: int, *, required: bool = False) -> int | None:
    if value in (None, ""):
        if required:
            raise ApplicationError(
                "CATALOG_IMPORT_INVALID", f"ردیف {row}: {label} الزامی است.", 422
            )
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or int(value) != value:
        raise ApplicationError(
            "CATALOG_IMPORT_INVALID", f"ردیف {row}: {label} باید عدد صحیح باشد.", 422
        )
    result = int(value)
    if result < 0 or result > 2**63 - 1:
        raise ApplicationError("CATALOG_IMPORT_INVALID", f"ردیف {row}: {label} معتبر نیست.", 422)
    return result


def parse_catalog_workbook(contents: bytes) -> CatalogWorkbook:
    if not contents or len(contents) > 10 * 1024 * 1024:
        raise ApplicationError(
            "CATALOG_IMPORT_INVALID", "فایل اکسل باید بین ۱ بایت تا ۱۰ مگابایت باشد.", 422
        )
    try:
        workbook = load_workbook(io.BytesIO(contents), read_only=True, data_only=True)
    except Exception as exc:
        raise ApplicationError(
            "CATALOG_IMPORT_INVALID", "فایل اکسل قابل خواندن نیست.", 422
        ) from exc
    profile_sheet = next(
        (s for s in workbook.worksheets if any(c.value == "شناسه" for c in s[7])), None
    )
    price_sheet = next(
        (s for s in workbook.worksheets if any(c.value == "شناسه کانال" for c in s[1])), None
    )
    if profile_sheet is None or price_sheet is None:
        raise ApplicationError(
            "CATALOG_IMPORT_INVALID", "ساختار برگه‌های کانال یا قیمت معتبر نیست.", 422
        )
    channels: list[ImportedChannel] = []
    seen_channels: set[str] = set()
    for row_number, row in enumerate(profile_sheet.iter_rows(min_row=8, values_only=True), 8):
        if row[0] is None:
            continue
        source_id = _text(row[0])
        if not source_id.isdigit():
            continue
        name, category, username, url = (_text(row[i]) for i in (3, 4, 5, 6))
        if (
            not source_id
            or not name
            or not category
            or not username
            or not re.fullmatch(r"https://t\.me/[A-Za-z0-9_]+", url)
        ):
            raise ApplicationError(
                "CATALOG_IMPORT_INVALID",
                f"ردیف {row_number}: مشخصات کانال کامل یا معتبر نیست.",
                422,
            )
        if source_id in seen_channels:
            raise ApplicationError(
                "CATALOG_IMPORT_INVALID", f"ردیف {row_number}: شناسه کانال تکراری است.", 422
            )
        seen_channels.add(source_id)
        channels.append(
            ImportedChannel(
                source_id,
                name,
                category,
                username.lstrip("@"),
                url,
                _integer(row[7], "تعداد اعضا", row_number),
                _integer(row[8], "میانگین بازدید", row_number),
                _integer(row[1], "صفحه منبع", row_number),
            )
        )
    plans: list[ImportedPlan] = []
    seen_plans: set[tuple[str, str]] = set()
    for row_number, row in enumerate(price_sheet.iter_rows(min_row=2, values_only=True), 2):
        if row[0] is None:
            continue
        channel_id, placement = _text(row[0]), _text(row[5])
        if not channel_id.isdigit():
            continue
        price = _integer(row[8], "قیمت نهایی", row_number, required=True)
        assert price is not None
        key = (channel_id, placement)
        if channel_id not in seen_channels or not placement or key in seen_plans:
            raise ApplicationError(
                "CATALOG_IMPORT_INVALID",
                f"ردیف {row_number}: ردیف قیمت تکراری یا کانال نامعتبر است.",
                422,
            )
        seen_plans.add(key)
        plans.append(
            ImportedPlan(
                channel_id,
                placement,
                _integer(row[6], "قیمت عادی", row_number),
                _integer(row[7], "قیمت جشنواره", row_number),
                price,
            )
        )
    if not channels or not plans:
        raise ApplicationError(
            "CATALOG_IMPORT_INVALID", "فایل باید حداقل یک کانال و یک قیمت داشته باشد.", 422
        )
    return CatalogWorkbook(tuple(channels), tuple(plans), hashlib.sha256(contents).hexdigest())


class CatalogImportService:
    def __init__(self, sessions) -> None:
        self._sessions = sessions

    async def preview(self, principal, account_id: UUID, contents: bytes) -> dict[str, Any]:
        async with WorkspaceRepository(self._sessions) as repo:
            await repo.require(principal, Permission.CATALOG_MANAGE)
            await self._account(repo, principal.organization_id, account_id)
        parsed = parse_catalog_workbook(contents)
        return {
            "digest": parsed.digest,
            "channels": len(parsed.channels),
            "plans": len(parsed.plans),
            "samples": [
                {
                    "channel": p.channel_source_id,
                    "placement": p.placement,
                    "price_minor_units": p.final_price,
                }
                for p in parsed.plans[:5]
            ],
        }

    async def commit(
        self, principal, account_id: UUID, filename: str, contents: bytes, digest: str
    ) -> dict[str, Any]:
        parsed = parse_catalog_workbook(contents)
        if digest != parsed.digest:
            raise ApplicationError(
                "CATALOG_IMPORT_DIGEST_MISMATCH", "فایل پس از پیش‌نمایش تغییر کرده است.", 409
            )
        now = datetime.now(UTC)
        async with WorkspaceRepository(self._sessions) as repo:
            await repo.require(principal, Permission.CATALOG_MANAGE)
            await self._account(repo, principal.organization_id, account_id)
            existing_import = await repo.session.scalar(
                select(CatalogImportRecord).where(
                    CatalogImportRecord.organization_id == principal.organization_id,
                    CatalogImportRecord.account_id == account_id,
                    CatalogImportRecord.source_digest == parsed.digest,
                )
            )
            if existing_import is not None:
                return {
                    "status": "already_imported",
                    "channels": existing_import.channel_count,
                    "plans": existing_import.plan_count,
                    "imported_at": existing_import.imported_at.isoformat(),
                }
            existing = {
                c.catalog_source_id: c
                for c in (
                    await repo.session.scalars(
                        select(ChannelRecord)
                        .where(
                            ChannelRecord.organization_id == principal.organization_id,
                            ChannelRecord.account_id == account_id,
                        )
                        .with_for_update()
                    )
                ).all()
                if c.catalog_source_id
            }
            channel_map: dict[str, ChannelRecord] = {}
            for item in parsed.channels:
                channel = existing.get(item.source_id)
                is_new = channel is None
                if channel is None:
                    channel = ChannelRecord(
                        organization_id=principal.organization_id,
                        account_id=account_id,
                        name=item.name,
                        catalog_source_id=item.source_id,
                    )
                    repo.session.add(channel)
                channel.name, channel.telegram_username, channel.public_url, channel.category = (
                    item.name,
                    item.username,
                    item.url,
                    item.category,
                )
                (
                    channel.subscribers,
                    channel.average_views,
                    channel.source_page,
                    channel.catalog_imported_at,
                ) = item.subscribers, item.average_views, item.source_page, now
                # SQLAlchemy applies the column default on INSERT. A new object
                # has no Python-side revision yet, so only persisted channels
                # receive an explicit revision increment on re-import.
                if not is_new:
                    channel.revision += 1
                await repo.session.flush()
                channel_map[item.source_id] = channel
            for item in parsed.plans:
                channel = channel_map[item.channel_source_id]
                code = "telegram-" + hashlib.sha256(item.placement.encode()).hexdigest()[:16]
                plan = await repo.session.scalar(
                    select(AdvertisingPlanRecord)
                    .where(
                        AdvertisingPlanRecord.organization_id == principal.organization_id,
                        AdvertisingPlanRecord.channel_id == channel.id,
                        AdvertisingPlanRecord.code == code,
                    )
                    .with_for_update()
                )
                if plan is None:
                    plan = AdvertisingPlanRecord(
                        organization_id=principal.organization_id, channel_id=channel.id, code=code
                    )
                    repo.session.add(plan)
                    await repo.session.flush()
                    number = 1
                else:
                    old = await repo.session.scalar(
                        select(PlanVersionRecord)
                        .where(
                            PlanVersionRecord.plan_id == plan.id,
                            PlanVersionRecord.state == "PUBLISHED",
                            PlanVersionRecord.valid_to.is_(None),
                        )
                        .with_for_update()
                    )
                    if (
                        old
                        and old.price_minor_units == item.final_price
                        and old.source_regular_price_minor_units == item.regular_price
                        and old.source_festival_price_minor_units == item.festival_price
                    ):
                        continue
                    if old:
                        old.valid_to = now
                    number = (
                        await repo.session.scalar(
                            select(PlanVersionRecord.version_number)
                            .where(PlanVersionRecord.plan_id == plan.id)
                            .order_by(PlanVersionRecord.version_number.desc())
                            .limit(1)
                        )
                    ) + 1
                repo.session.add(
                    PlanVersionRecord(
                        organization_id=principal.organization_id,
                        plan_id=plan.id,
                        version_number=number,
                        state="PUBLISHED",
                        name=item.placement,
                        description=f"جایگاه تبلیغاتی {item.placement}",
                        price_minor_units=item.final_price,
                        currency="IRR",
                        valid_from=now,
                        published_at=now,
                        source_regular_price_minor_units=item.regular_price,
                        source_festival_price_minor_units=item.festival_price,
                    )
                )
            repo.session.add(
                CatalogImportRecord(
                    organization_id=principal.organization_id,
                    account_id=account_id,
                    source_digest=parsed.digest,
                    filename=filename[:255] or "catalog.xlsx",
                    channel_count=len(parsed.channels),
                    plan_count=len(parsed.plans),
                    imported_at=now,
                )
            )
            repo.audit(
                principal,
                "TELEGRAM_CATALOG_IMPORTED",
                account_id,
                {
                    "channels": len(parsed.channels),
                    "plans": len(parsed.plans),
                    "digest": parsed.digest,
                },
            )
            await repo.commit()
        return {
            "status": "imported",
            "channels": len(parsed.channels),
            "plans": len(parsed.plans),
            "imported_at": now.isoformat(),
        }

    @staticmethod
    async def _account(repo, organization_id: UUID, account_id: UUID) -> None:
        account = await repo.session.scalar(
            select(MessagingAccountRecord).where(
                MessagingAccountRecord.id == account_id,
                MessagingAccountRecord.organization_id == organization_id,
                MessagingAccountRecord.state == "ACTIVE",
            )
        )
        if account is None:
            raise ApplicationError("ACCOUNT_NOT_FOUND", "حساب فعال پیدا نشد.", 404)


def decode_workbook(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise ApplicationError("CATALOG_IMPORT_INVALID", "محتوای فایل معتبر نیست.", 422) from exc
