# mypy: disable-error-code="no-untyped-def"
from datetime import datetime
from uuid import UUID

from ad_ops.domains.audit.entities import AuditEvent
from ad_ops.domains.catalog.entities import DraftData, PlanHistory, PlanVersionView
from ad_ops.domains.catalog.ports import CatalogUnitOfWorkFactory
from ad_ops.domains.catalog.rules import is_eligible, validate_draft
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
from ad_ops.shared.errors import permission_denied


class CatalogService:
    def __init__(self, uow_factory: CatalogUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def create_account(self, principal: Principal, name: str, correlation_id: str):
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.ACCOUNT_MANAGE)
            result = await uow.create_account(principal.organization_id, name.strip())
            await self._audit(
                uow, principal, "ACCOUNT_CREATED", "account", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def create_channel(
        self, principal: Principal, account_id: UUID, name: str, correlation_id: str
    ):
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.CHANNEL_MANAGE)
            result = await uow.create_channel(principal.organization_id, account_id, name.strip())
            await self._audit(
                uow, principal, "CHANNEL_CREATED", "channel", result.id, correlation_id
            )
            await uow.commit()
            return result

    async def update_channel(
        self,
        principal: Principal,
        channel_id: UUID,
        *,
        name: str | None,
        retire: bool,
        expected_revision: int,
        correlation_id: str,
    ):
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.CHANNEL_MANAGE, channel_id)
            result = await uow.update_channel(
                principal.organization_id,
                channel_id,
                name.strip() if name else None,
                retire,
                expected_revision,
            )
            await self._audit(
                uow,
                principal,
                "CHANNEL_RETIRED" if retire else "CHANNEL_UPDATED",
                "channel",
                channel_id,
                correlation_id,
            )
            await uow.commit()
            return result

    async def create_plan(
        self,
        principal: Principal,
        channel_id: UUID,
        code: str,
        data: DraftData,
        correlation_id: str,
    ) -> PlanVersionView:
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.CATALOG_MANAGE, channel_id)
            result = await uow.create_plan(
                principal.organization_id, channel_id, code.strip().upper(), validate_draft(data)
            )
            await self._audit(
                uow, principal, "CATALOG_PLAN_DRAFT_CREATED", "plan", result.plan_id, correlation_id
            )
            await uow.commit()
            return result

    async def create_draft_version(
        self, principal: Principal, plan_id: UUID, expected_plan_revision: int, correlation_id: str
    ) -> PlanVersionView:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_plan(principal.organization_id, plan_id)
            await self._require(uow, principal, Permission.CATALOG_MANAGE, channel_id)
            result = await uow.create_draft_version(
                principal.organization_id, plan_id, expected_plan_revision
            )
            await self._audit(
                uow,
                principal,
                "CATALOG_PLAN_DRAFT_CREATED",
                "plan_version",
                result.id,
                correlation_id,
            )
            await uow.commit()
            return result

    async def update_draft(
        self,
        principal: Principal,
        version_id: UUID,
        expected_revision: int,
        data: DraftData,
        correlation_id: str,
    ) -> PlanVersionView:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_version(principal.organization_id, version_id)
            await self._require(uow, principal, Permission.CATALOG_MANAGE, channel_id)
            current = await uow.update_draft(
                principal.organization_id, version_id, expected_revision, validate_draft(data)
            )
            await self._audit(
                uow,
                principal,
                "CATALOG_PLAN_DRAFT_UPDATED",
                "plan_version",
                version_id,
                correlation_id,
            )
            await uow.commit()
            return current

    async def publish(
        self, principal: Principal, version_id: UUID, expected_revision: int, correlation_id: str
    ) -> PlanVersionView:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_version(principal.organization_id, version_id)
            await self._require(uow, principal, Permission.CATALOG_MANAGE, channel_id)
            result = await uow.publish(principal.organization_id, version_id, expected_revision)
            await self._audit(
                uow,
                principal,
                "CATALOG_PLAN_VERSION_PUBLISHED",
                "plan_version",
                version_id,
                correlation_id,
            )
            await uow.commit()
            return result

    async def retire(
        self, principal: Principal, plan_id: UUID, expected_revision: int, correlation_id: str
    ) -> PlanHistory:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_plan(principal.organization_id, plan_id)
            await self._require(uow, principal, Permission.CATALOG_MANAGE, channel_id)
            result = await uow.retire_plan(principal.organization_id, plan_id, expected_revision)
            await self._audit(
                uow, principal, "CATALOG_PLAN_RETIRED", "plan", plan_id, correlation_id
            )
            await uow.commit()
            return result

    async def current(
        self, principal: Principal, channel_id: UUID, at: datetime
    ) -> tuple[PlanVersionView, ...]:
        if at.tzinfo is None:
            from ad_ops.shared.errors import ApplicationError

            raise ApplicationError(
                "INVALID_AS_OF", "The as-of timestamp must include a timezone.", 422
            )
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.CATALOG_READ, channel_id)
            return await uow.current(principal.organization_id, channel_id, at)

    async def eligible(
        self,
        principal: Principal,
        channel_id: UUID,
        at: datetime,
        criteria: dict[str, str],
    ) -> tuple[PlanVersionView, ...]:
        current = await self.current(principal, channel_id, at)
        return tuple(plan for plan in current if is_eligible(plan.data.eligibility_rules, criteria))

    async def history(self, principal: Principal, plan_id: UUID) -> PlanHistory:
        async with self._uow_factory() as uow:
            channel_id = await uow.channel_for_plan(principal.organization_id, plan_id)
            await self._require(uow, principal, Permission.CATALOG_READ, channel_id)
            history = await uow.history(principal.organization_id, plan_id)
            return history

    async def _require(
        self, uow, principal: Principal, permission: Permission, channel_id: UUID | None = None
    ) -> None:
        if not await uow.has_permission(
            principal.organization_id, principal.user_id, permission, channel_id
        ):
            raise permission_denied()

    async def _audit(
        self,
        uow,
        principal: Principal,
        event_type: str,
        target_type: str,
        target_id: UUID,
        correlation_id: str,
    ) -> None:
        await uow.append_audit(
            AuditEvent(
                event_type=event_type,
                outcome="SUCCESS",
                organization_id=principal.organization_id,
                actor_user_id=principal.user_id,
                target_type=target_type,
                target_id=target_id,
                correlation_id=correlation_id,
            )
        )
