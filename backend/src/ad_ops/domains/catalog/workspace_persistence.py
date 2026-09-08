# mypy: disable-error-code="no-untyped-def,no-untyped-call,no-any-return,type-arg"
"""Transactional administration repository for the catalog workspace."""

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import exists, func, or_, select, text

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.content import ContentCreate, ContentEdit
from ad_ops.domains.catalog.content_persistence import (
    CatalogCommandRecord,
    ContentRecord,
    ContentVersionRecord,
    PlanSupersessionRecord,
)
from ad_ops.domains.catalog.persistence import (
    AdvertisingPlanRecord,
    ChannelRecord,
    MessagingAccountRecord,
    PlanVersionRecord,
    SqlAlchemyCatalogUnitOfWork,
)
from ad_ops.domains.conversations.persistence import BusinessConnectionRecord, ConversationRecord
from ad_ops.domains.identity.permissions import Permission
from ad_ops.domains.identity.persistence import (
    PermissionRecord,
    ResourceAssignmentRecord,
    RolePermissionRecord,
)
from ad_ops.shared.errors import ApplicationError, permission_denied


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


class WorkspaceRepository(SqlAlchemyCatalogUnitOfWork):
    async def require(self, principal, permission, channel_id=None):
        if not await self.has_permission(
            principal.organization_id, principal.user_id, permission, channel_id
        ):
            raise permission_denied()

    async def scope(self, principal, permission, column):
        if await self.has_permission(principal.organization_id, principal.user_id, permission):
            return True
        return column.in_(
            select(ResourceAssignmentRecord.resource_id)
            .join(
                RolePermissionRecord,
                RolePermissionRecord.role_id == ResourceAssignmentRecord.role_id,
            )
            .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
            .where(
                ResourceAssignmentRecord.organization_id == principal.organization_id,
                ResourceAssignmentRecord.user_id == principal.user_id,
                ResourceAssignmentRecord.revoked_at.is_(None),
                ResourceAssignmentRecord.resource_type == "CHANNEL",
                PermissionRecord.code == permission.value,
            )
        )

    def audit(self, principal, action, target, details=None):
        self.session.add(
            AuditEventRecord(
                organization_id=principal.organization_id,
                actor_user_id=principal.user_id,
                event_type=action,
                outcome="SUCCESS",
                target_type="catalog",
                target_id=target,
                details=details or {},
            )
        )

    async def capabilities(self, principal):
        organization = [
            p.value
            for p in Permission
            if await self.has_permission(principal.organization_id, principal.user_id, p)
        ]
        scoped = (
            await self.session.execute(
                select(ResourceAssignmentRecord.resource_id, PermissionRecord.code)
                .join(
                    RolePermissionRecord,
                    RolePermissionRecord.role_id == ResourceAssignmentRecord.role_id,
                )
                .join(PermissionRecord, PermissionRecord.id == RolePermissionRecord.permission_id)
                .where(
                    ResourceAssignmentRecord.organization_id == principal.organization_id,
                    ResourceAssignmentRecord.user_id == principal.user_id,
                    ResourceAssignmentRecord.revoked_at.is_(None),
                    ResourceAssignmentRecord.resource_type == "CHANNEL",
                )
            )
        ).all()
        return {
            "organization": organization,
            "channels": [{"id": str(r[0]), "permission": r[1]} for r in scoped],
        }

    async def accounts(self, principal, offset=0, limit=50):
        allowed = await self.has_permission(
            principal.organization_id, principal.user_id, Permission.ACCOUNT_READ
        )
        scope = (
            True
            if allowed
            else MessagingAccountRecord.id.in_(
                select(ChannelRecord.account_id).where(
                    ChannelRecord.organization_id == principal.organization_id,
                    await self.scope(principal, Permission.CHANNEL_READ, ChannelRecord.id),
                )
            )
        )
        query = select(MessagingAccountRecord).where(
            MessagingAccountRecord.organization_id == principal.organization_id, scope
        )
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self.session.scalars(
            query.order_by(MessagingAccountRecord.id).offset(offset).limit(limit)
        )
        items = []
        for row in rows:
            connected = await self.session.scalar(
                select(
                    exists().where(
                        BusinessConnectionRecord.account_id == row.id,
                        BusinessConnectionRecord.organization_id == principal.organization_id,
                        BusinessConnectionRecord.state == "ACTIVE",
                        BusinessConnectionRecord.can_reply.is_(True),
                    )
                )
            )
            items.append(
                {
                    "id": str(row.id),
                    "name": row.name,
                    "state": row.state,
                    "connected": bool(connected),
                    "revision": row.revision,
                    "autonomous_enabled": row.autonomous_messaging_enabled,
                }
            )
        return {"items": items, "total": total, "offset": offset, "limit": limit}

    async def channels(self, principal, search="", offset=0, limit=50):
        query = select(ChannelRecord).where(
            ChannelRecord.organization_id == principal.organization_id,
            await self.scope(principal, Permission.CHANNEL_READ, ChannelRecord.id),
        )
        if search:
            query = query.where(ChannelRecord.name.contains(search, autoescape=True))
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self.session.scalars(
            query.order_by(ChannelRecord.name, ChannelRecord.id).offset(offset).limit(limit)
        )
        return {
            "items": [
                {
                    "id": str(r.id),
                    "account_id": str(r.account_id),
                    "name": r.name,
                    "state": r.state,
                    "revision": r.revision,
                }
                for r in rows
            ],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    async def channel(self, principal, channel_id):
        await self.require(principal, Permission.CHANNEL_READ, channel_id)
        row = await self.session.scalar(
            select(ChannelRecord).where(
                ChannelRecord.id == channel_id,
                ChannelRecord.organization_id == principal.organization_id,
            )
        )
        if row is None:
            raise ApplicationError("CHANNEL_NOT_FOUND", "کانال پیدا نشد.", 404)
        self.audit(principal, "CHANNEL_READ", row.id)
        return {
            "id": str(row.id),
            "name": row.name,
            "account_id": str(row.account_id),
            "state": row.state,
            "revision": row.revision,
        }

    async def plans(self, principal, channel_id, offset=0, limit=50):
        await self.require(principal, Permission.CATALOG_READ, channel_id)
        query = select(AdvertisingPlanRecord).where(
            AdvertisingPlanRecord.organization_id == principal.organization_id,
            AdvertisingPlanRecord.channel_id == channel_id,
        )
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list(
            await self.session.scalars(
                query.order_by(AdvertisingPlanRecord.code).offset(offset).limit(limit)
            )
        )
        from dataclasses import asdict

        return {
            "items": [asdict(await self.history(principal.organization_id, r.id)) for r in rows],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    async def overview(self, principal):
        counts = {}
        for name, model, permission, column in [
            ("channels", ChannelRecord, Permission.CHANNEL_READ, ChannelRecord.id),
            (
                "plans",
                AdvertisingPlanRecord,
                Permission.CATALOG_READ,
                AdvertisingPlanRecord.channel_id,
            ),
            ("knowledge", ContentRecord, Permission.KNOWLEDGE_READ, ContentRecord.channel_id),
        ]:
            counts[name] = await self.session.scalar(
                select(func.count())
                .select_from(model)
                .where(
                    model.organization_id == principal.organization_id,
                    await self.scope(principal, permission, column),
                )
            )
        counts["conversations"] = None
        counts["unassigned"] = None
        if await self.has_permission(
            principal.organization_id, principal.user_id, Permission.CONVERSATION_READ
        ):
            from ad_ops.domains.conversations.persistence import ConversationAssignmentRecord

            counts["conversations"] = await self.session.scalar(
                select(func.count())
                .select_from(ConversationRecord)
                .where(ConversationRecord.organization_id == principal.organization_id)
            )
            counts["unassigned"] = await self.session.scalar(
                select(func.count())
                .select_from(ConversationRecord)
                .where(
                    ConversationRecord.organization_id == principal.organization_id,
                    ~exists().where(
                        ConversationAssignmentRecord.conversation_id == ConversationRecord.id,
                        ConversationAssignmentRecord.released_at.is_(None),
                    ),
                )
            )
        published_profiles = await self.session.scalar(
            select(func.count())
            .select_from(ContentRecord)
            .join(ContentVersionRecord, ContentVersionRecord.content_id == ContentRecord.id)
            .where(
                ContentRecord.organization_id == principal.organization_id,
                ContentRecord.kind == "PROFILE",
                ContentRecord.archived_at.is_(None),
                ContentVersionRecord.state == "PUBLISHED",
                ContentVersionRecord.withdrawn_at.is_(None),
                await self.scope(principal, Permission.CHANNEL_READ, ContentRecord.channel_id),
            )
        )
        published_knowledge = await self.session.scalar(
            select(func.count())
            .select_from(ContentRecord)
            .join(ContentVersionRecord, ContentVersionRecord.content_id == ContentRecord.id)
            .where(
                ContentRecord.organization_id == principal.organization_id,
                ContentRecord.kind != "PROFILE",
                ContentRecord.archived_at.is_(None),
                ContentVersionRecord.state == "PUBLISHED",
                ContentVersionRecord.withdrawn_at.is_(None),
                await self.scope(principal, Permission.KNOWLEDGE_READ, ContentRecord.channel_id),
            )
        )
        accounts = await self.accounts(principal)
        published_plans = await self.session.scalar(
            select(func.count())
            .select_from(PlanVersionRecord)
            .join(AdvertisingPlanRecord, AdvertisingPlanRecord.id == PlanVersionRecord.plan_id)
            .where(
                PlanVersionRecord.organization_id == principal.organization_id,
                PlanVersionRecord.state == "PUBLISHED",
                AdvertisingPlanRecord.state == "ACTIVE",
                await self.scope(
                    principal, Permission.CATALOG_READ, AdvertisingPlanRecord.channel_id
                ),
            )
        )
        self.audit(principal, "WORKSPACE_OVERVIEW_READ", principal.organization_id)
        return {
            "counts": counts,
            "setup": {
                "account": any(a["connected"] for a in accounts["items"]),
                "profile": bool(published_profiles),
                "plan": bool(published_plans),
                "knowledge": bool(published_knowledge),
            },
        }

    async def content_view(self, principal, row):
        permission = Permission.CHANNEL_READ if row.kind == "PROFILE" else Permission.KNOWLEDGE_READ
        await self.require(principal, permission, row.channel_id)
        versions = list(
            await self.session.scalars(
                select(ContentVersionRecord)
                .where(
                    ContentVersionRecord.content_id == row.id,
                    ContentVersionRecord.organization_id == principal.organization_id,
                )
                .order_by(ContentVersionRecord.version.desc())
            )
        )
        return {
            "id": str(row.id),
            "channel_id": str(row.channel_id) if row.channel_id else None,
            "kind": row.kind,
            "revision": row.revision,
            "archived": row.archived_at is not None,
            "internal_notes": row.internal_notes,
            "versions": [
                {
                    "id": str(v.id),
                    "version": v.version,
                    "state": v.state,
                    "data": v.payload,
                    "published_at": v.published_at,
                    "withdrawn_at": v.withdrawn_at,
                }
                for v in versions
            ],
        }

    async def content_list(self, principal, channel_id=None, offset=0, limit=50, kind=None):
        knowledge_scope = await self.scope(
            principal, Permission.KNOWLEDGE_READ, ContentRecord.channel_id
        )
        profile_scope = await self.scope(
            principal, Permission.CHANNEL_READ, ContentRecord.channel_id
        )
        query = select(ContentRecord).where(
            ContentRecord.organization_id == principal.organization_id,
            or_(
                (ContentRecord.kind == "PROFILE") & profile_scope,
                (ContentRecord.kind != "PROFILE") & knowledge_scope,
            ),
        )
        if channel_id:
            query = query.where(ContentRecord.channel_id == channel_id)
        if kind:
            query = query.where(ContentRecord.kind == kind)
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list(
            await self.session.scalars(query.order_by(ContentRecord.id).offset(offset).limit(limit))
        )
        self.audit(principal, "CATALOG_CONTENT_LIST_READ", principal.organization_id)
        return {
            "items": [await self.content_view(principal, r) for r in rows],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    async def content_locked(self, principal, content_id, manage=True):
        row = await self.session.scalar(
            select(ContentRecord)
            .where(
                ContentRecord.id == content_id,
                ContentRecord.organization_id == principal.organization_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ApplicationError("CONTENT_NOT_FOUND", "محتوا پیدا نشد.", 404)
        permission = (
            (Permission.CHANNEL_MANAGE if manage else Permission.CHANNEL_READ)
            if row.kind == "PROFILE"
            else (Permission.KNOWLEDGE_MANAGE if manage else Permission.KNOWLEDGE_READ)
        )
        await self.require(principal, permission, row.channel_id)
        return row

    async def create_content(self, principal, body: ContentCreate):
        await self.require(
            principal,
            Permission.CHANNEL_MANAGE if body.kind == "PROFILE" else Permission.KNOWLEDGE_MANAGE,
            body.channel_id,
        )
        if body.channel_id:
            channel = await self.session.scalar(
                select(ChannelRecord)
                .where(
                    ChannelRecord.id == body.channel_id,
                    ChannelRecord.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            if channel is None or channel.state != "ACTIVE":
                raise ApplicationError("CHANNEL_NOT_ACTIVE", "کانال فعال پیدا نشد.", 409)
            if body.kind == "PROFILE" and await self.session.scalar(
                select(ContentRecord.id).where(
                    ContentRecord.channel_id == body.channel_id, ContentRecord.kind == "PROFILE"
                )
            ):
                raise ApplicationError("PROFILE_EXISTS", "پروفایل کانال از قبل وجود دارد.", 409)
        row = ContentRecord(
            organization_id=principal.organization_id,
            channel_id=body.channel_id,
            kind=body.kind,
            internal_notes=body.internal_notes,
        )
        self.session.add(row)
        await self.session.flush()
        self.session.add(
            ContentVersionRecord(
                organization_id=principal.organization_id,
                content_id=row.id,
                version=1,
                payload=body.data.model_dump(mode="json"),
                created_at=datetime.now(UTC),
            )
        )
        await self.session.flush()
        self.audit(principal, "CONTENT_DRAFT_CREATED", row.id)
        return await self.content_view(principal, row)

    async def edit_content(self, principal, content_id, body: ContentEdit):
        row = await self.content_locked(principal, content_id)
        self.check_revision(row, body.expected_revision)
        if row.archived_at:
            raise ApplicationError("CONTENT_ARCHIVED", "محتوا بایگانی شده است.", 409)
        ContentCreate(kind=row.kind, channel_id=row.channel_id, data=body.data)
        versions = list(
            await self.session.scalars(
                select(ContentVersionRecord)
                .where(ContentVersionRecord.content_id == row.id)
                .order_by(ContentVersionRecord.version.desc())
            )
        )
        latest = versions[0]
        if latest.state == "DRAFT":
            latest.payload = body.data.model_dump(mode="json")
        else:
            self.session.add(
                ContentVersionRecord(
                    organization_id=principal.organization_id,
                    content_id=row.id,
                    version=latest.version + 1,
                    payload=body.data.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
        row.internal_notes = body.internal_notes
        row.revision += 1
        await self.session.flush()
        self.audit(principal, "CONTENT_DRAFT_SAVED", row.id)
        return await self.content_view(principal, row)

    @staticmethod
    def check_revision(row, expected):
        if row.revision != expected:
            raise ApplicationError(
                "REVISION_CONFLICT", "این رکورد تغییر کرده است؛ دوباره بارگذاری کنید.", 409
            )

    async def preview_content(self, principal, content_id):
        row = await self.content_locked(principal, content_id, manage=False)
        version = await self.session.scalar(
            select(ContentVersionRecord)
            .where(ContentVersionRecord.content_id == row.id)
            .order_by(ContentVersionRecord.version.desc())
            .limit(1)
        )
        if version is None:
            raise ApplicationError("CONTENT_NOT_FOUND", "نسخه پیدا نشد.", 404)
        return {
            "data": version.payload,
            "preview_digest": digest([str(row.id), row.revision, version.payload]),
        }

    async def publish_content(self, principal, content_id, body):
        row = await self.content_locked(principal, content_id)
        self.check_revision(row, body.expected_revision)
        if row.archived_at:
            raise ApplicationError("CONTENT_ARCHIVED", "محتوا بایگانی شده است.", 409)
        versions = list(
            await self.session.scalars(
                select(ContentVersionRecord)
                .where(ContentVersionRecord.content_id == row.id)
                .order_by(ContentVersionRecord.version.desc())
            )
        )
        draft = versions[0]
        if draft.state != "DRAFT" or body.preview_digest != digest(
            [str(row.id), row.revision, draft.payload]
        ):
            raise ApplicationError("PREVIEW_REQUIRED", "پیش‌نمایش آخرین پیش‌نویس را بررسی کنید.", 409)
        now = datetime.now(UTC)
        for v in versions[1:]:
            if v.state == "PUBLISHED" and v.withdrawn_at is None:
                v.withdrawn_at = now
        draft.state = "PUBLISHED"
        draft.published_at = now
        row.revision += 1
        self.audit(principal, "CONTENT_PUBLISHED", row.id, {"version_id": str(draft.id)})
        await self.session.flush()
        return await self.content_view(principal, row)

    async def archive_content(self, principal, content_id, revision):
        row = await self.content_locked(principal, content_id)
        self.check_revision(row, revision)
        if row.archived_at is None:
            row.archived_at = datetime.now(UTC)
            row.revision += 1
            self.audit(principal, "CONTENT_ARCHIVED", row.id)
        return await self.content_view(principal, row)

    async def command(self, principal, key, payload, operation):
        # Organization/key advisory lock serializes retries before checking the journal.
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{principal.organization_id}:{key}"},
        )
        fingerprint = digest([str(principal.user_id), payload])
        existing = await self.session.get(CatalogCommandRecord, (principal.organization_id, key))
        if existing:
            if existing.fingerprint != fingerprint:
                raise ApplicationError(
                    "IDEMPOTENCY_CONFLICT", "کلید تکرار برای درخواست دیگری استفاده شده است.", 409
                )
            return existing.result
        result = await operation()
        result = json.loads(json.dumps(result, default=str))
        self.session.add(
            CatalogCommandRecord(
                organization_id=principal.organization_id,
                key=key,
                fingerprint=fingerprint,
                result=result,
            )
        )
        return result

    async def replace_plan(self, principal, version_id, revision):
        channel_id = await self.channel_for_version(principal.organization_id, version_id)
        await self.require(principal, Permission.CATALOG_MANAGE, channel_id)
        version, plan = await self._version_locked(
            principal.organization_id, version_id, lock_plan=True
        )
        self.check_revision(version, revision)
        if version.state != "DRAFT" or version.valid_from < datetime.now(UTC):
            raise ApplicationError(
                "REPLACEMENT_DATE_INVALID",
                "نسخه جایگزین باید پیش‌نویس و زمان شروع آن در آینده باشد.",
                422,
            )
        current = list(
            await self.session.scalars(
                select(PlanVersionRecord).where(
                    PlanVersionRecord.plan_id == plan.id,
                    PlanVersionRecord.state == "PUBLISHED",
                    PlanVersionRecord.valid_from < version.valid_from,
                    or_(
                        PlanVersionRecord.valid_to.is_(None),
                        PlanVersionRecord.valid_to > version.valid_from,
                    ),
                    ~exists().where(PlanSupersessionRecord.version_id == PlanVersionRecord.id),
                )
            )
        )
        if len(current) != 1:
            raise ApplicationError(
                "REPLACEMENT_TARGET_INVALID", "دقیقاً یک نسخه جاری باید جایگزین شود.", 409
            )
        self.session.add(
            PlanSupersessionRecord(
                version_id=current[0].id,
                organization_id=principal.organization_id,
                replacement_id=version.id,
                effective_at=version.valid_from,
            )
        )
        await self.session.flush()
        result = await self.publish(principal.organization_id, version.id, revision)
        self.audit(
            principal,
            "PLAN_VERSION_REPLACED",
            plan.id,
            {"replaced_version": str(current[0].id), "version": str(version.id)},
        )
        from dataclasses import asdict

        return asdict(result)
