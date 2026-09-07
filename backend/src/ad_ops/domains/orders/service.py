import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.permissions import Permission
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
from ad_ops.domains.orders.ports import (
    CommercialUnitOfWork,
    CommercialUnitOfWorkFactory,
    ReceiptStorage,
)
from ad_ops.shared.errors import ApplicationError, permission_denied

Clock = Callable[[], datetime]


class CommercialService:
    def __init__(
        self,
        uow_factory: CommercialUnitOfWorkFactory,
        storage: ReceiptStorage,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._storage = storage
        self._clock = clock or (lambda: datetime.now(UTC))

    async def create_requirement(
        self, principal: Principal, conversation_id: UUID | None, requirements: dict[str, object]
    ) -> RequirementView:
        if not requirements:
            raise ApplicationError(
                "CAMPAIGN_REQUIREMENTS_EMPTY", "Campaign requirements are required.", 422
            )
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.QUOTATION_MANAGE)
            result = await uow.create_requirement(
                principal.organization_id,
                conversation_id,
                requirements,
                principal.user_id,
                self._clock(),
            )
            await uow.commit()
            return result

    async def capture_requirement(
        self,
        principal: Principal,
        conversation_id: UUID,
        requirements: dict[str, object],
        idempotency_key: str,
    ) -> RequirementView:
        """Idempotent requirement command used by resumable automation."""

        if not requirements:
            raise ApplicationError(
                "CAMPAIGN_REQUIREMENTS_EMPTY", "Campaign requirements are required.", 422
            )
        key = self._key(idempotency_key)
        request_hash = self._hash(conversation_id, requirements)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.QUOTATION_MANAGE)
            result = await uow.create_requirement(
                principal.organization_id,
                conversation_id,
                requirements,
                principal.user_id,
                self._clock(),
                key,
                request_hash,
            )
            await uow.commit()
            return result

    async def request_discount(
        self,
        principal: Principal,
        requirement_id: UUID,
        amount: int,
        currency: str,
        reason: str,
        idempotency_key: str,
    ) -> DiscountRequestView:
        if amount <= 0 or not reason.strip():
            raise ApplicationError(
                "DISCOUNT_REQUEST_INVALID", "Discount amount and reason are required.", 422
            )
        currency = self._currency(currency)
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.DISCOUNT_REQUEST)
            result = await uow.request_discount(
                principal.organization_id,
                requirement_id,
                amount,
                currency,
                reason.strip(),
                principal.user_id,
                self._clock(),
                key,
                self._hash(requirement_id, amount, currency, reason.strip()),
            )
            await uow.commit()
            return result

    async def review_discount(
        self, principal: Principal, request_id: UUID, decision: ReviewDecision, reason: str
    ) -> DiscountRequestView:
        if not reason.strip():
            raise ApplicationError(
                "DECISION_REASON_REQUIRED", "A decision reason is required.", 422
            )
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.DISCOUNT_REVIEW)
            result = await uow.review_discount(
                principal.organization_id,
                request_id,
                decision,
                reason.strip(),
                principal.user_id,
                self._clock(),
            )
            await uow.commit()
            return result

    async def create_quotation(
        self,
        principal: Principal,
        requirement_id: UUID,
        plan_version_ids: tuple[UUID, ...],
        discount_request_id: UUID | None,
        expires_at: datetime,
        idempotency_key: str,
    ) -> QuotationView:
        if not plan_version_ids or expires_at <= self._clock():
            raise ApplicationError(
                "QUOTATION_INVALID", "Quotation lines and a future expiry are required.", 422
            )
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.QUOTATION_MANAGE)
            result = await uow.create_quotation(
                principal.organization_id,
                requirement_id,
                plan_version_ids,
                discount_request_id,
                expires_at,
                principal.user_id,
                self._clock(),
                key,
                self._hash(requirement_id, plan_version_ids, discount_request_id, expires_at),
            )
            await uow.commit()
            return result

    async def create_order(
        self, principal: Principal, quotation_id: UUID, idempotency_key: str
    ) -> OrderView:
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.ORDER_MANAGE)
            result = await uow.create_order(
                principal.organization_id,
                quotation_id,
                principal.user_id,
                self._clock(),
                key,
                self._hash(quotation_id),
            )
            await uow.commit()
            return result

    async def submit_receipt(
        self,
        principal: Principal,
        order_id: UUID,
        content_type: str,
        data: bytes,
        idempotency_key: str,
    ) -> ReceiptView:
        key = self._key(idempotency_key)
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.ORDER_MANAGE)
        # A stable object key makes a retried upload overwrite the same private object
        # instead of leaving an orphan before the idempotent database command returns.
        content_sha256 = hashlib.sha256(data).hexdigest()
        receipt_id = uuid5(NAMESPACE_URL, f"{principal.organization_id}:{key}:{content_sha256}")
        async with self._uow_factory() as uow:
            await uow.validate_receipt_submission(principal.organization_id, order_id)
        stored = await self._storage.store(
            organization_id=principal.organization_id,
            receipt_id=receipt_id,
            content_type=content_type,
            data=data,
        )
        async with self._uow_factory() as uow:
            result = await uow.attach_receipt(
                principal.organization_id,
                order_id,
                stored,
                principal.user_id,
                self._clock(),
                key,
                self._hash(order_id, stored.sha256),
            )
            await uow.commit()
            return result

    async def review_receipt(
        self,
        principal: Principal,
        receipt_id: UUID,
        decision: ReviewDecision,
        reason: str,
        observed_minor_units: int | None,
    ) -> ReceiptView:
        if not reason.strip() or observed_minor_units is not None and observed_minor_units < 0:
            raise ApplicationError(
                "FINANCE_REVIEW_INVALID", "A valid review reason and amount are required.", 422
            )
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.PAYMENT_REVIEW)
            result = await uow.review_receipt(
                principal.organization_id,
                receipt_id,
                decision,
                reason.strip(),
                principal.user_id,
                observed_minor_units,
                self._clock(),
            )
            await uow.commit()
            return result

    async def decide_approval(
        self, principal: Principal, approval_id: UUID, decision: ReviewDecision, reason: str
    ) -> ChannelApprovalView:
        if not reason.strip():
            raise ApplicationError(
                "DECISION_REASON_REQUIRED", "A decision reason is required.", 422
            )
        async with self._uow_factory() as uow:
            channel_id = await uow.approval_channel(principal.organization_id, approval_id)
            if channel_id is None:
                raise ApplicationError("APPROVAL_NOT_FOUND", "The approval was not found.", 404)
            await self._require(uow, principal, Permission.APPROVAL_REVIEW, channel_id)
            result = await uow.decide_approval(
                principal.organization_id,
                approval_id,
                decision,
                reason.strip(),
                principal.user_id,
                self._clock(),
            )
            await uow.commit()
            return result

    async def receipt_access(self, principal: Principal, receipt_id: UUID) -> PrivateObjectAccess:
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.PAYMENT_READ)
            key = await uow.receipt_object_key(
                principal.organization_id, receipt_id, principal.user_id
            )
            await uow.commit()
        if key is None:
            raise ApplicationError("RECEIPT_NOT_FOUND", "The receipt was not found.", 404)
        return await self._storage.access(key, self._clock())

    async def list_orders(self, principal: Principal) -> tuple[OrderView, ...]:
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.ORDER_READ)
            return await uow.list_orders(principal.organization_id)

    async def list_receipts(
        self, principal: Principal, *, awaiting_only: bool = True
    ) -> tuple[ReceiptView, ...]:
        async with self._uow_factory() as uow:
            await self._require(uow, principal, Permission.PAYMENT_READ)
            return await uow.list_receipts(principal.organization_id, awaiting_only)

    async def list_approvals(self, principal: Principal) -> tuple[ChannelApprovalView, ...]:
        async with self._uow_factory() as uow:
            return await uow.list_approvals(principal.organization_id, principal.user_id)

    async def _require(
        self,
        uow: CommercialUnitOfWork,
        principal: Principal,
        permission: Permission,
        channel_id: UUID | None = None,
    ) -> None:
        if not await uow.has_permission(
            principal.organization_id, principal.user_id, permission, channel_id
        ):
            raise permission_denied()

    def _key(self, value: str) -> str:
        clean = value.strip()
        if not clean or len(clean) > 128:
            raise ApplicationError(
                "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key is required.", 422
            )
        return clean

    def _currency(self, value: str) -> str:
        clean = value.strip().upper()
        if len(clean) != 3 or not clean.isalpha():
            raise ApplicationError("CURRENCY_INVALID", "Currency must be a three-letter code.", 422)
        return clean

    def _hash(self, *values: object) -> str:
        return hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()
