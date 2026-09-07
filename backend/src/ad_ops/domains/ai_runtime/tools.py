"""Schema-validated narrow tools backed only by authoritative application services."""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Protocol, TypeVar, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from ad_ops.domains.catalog.service import CatalogService
from ad_ops.domains.conversations.service import InboxService
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.inventory.service import InventoryService
from ad_ops.domains.orders.entities import ChannelApprovalView, OrderView, ReceiptView
from ad_ops.domains.orders.service import CommercialService
from ad_ops.shared.errors import ApplicationError


class ToolName(StrEnum):
    DISCOVER_PLANS = "get_eligible_plans"
    SLOT_AVAILABILITY = "get_slot_availability"
    CAPTURE_REQUIREMENTS = "capture_requirements"
    DRAFT_QUOTATION = "draft_quotation"
    REQUEST_SLOT_HOLD = "request_slot_hold"
    REQUEST_DISCOUNT = "submit_discount_request"
    ATTACH_RECEIPT = "attach_receipt"
    LOOKUP_STATUS = "lookup_status"
    ESCALATE = "escalate_to_human"


class StatusKind(StrEnum):
    ORDER = "order"
    PAYMENT = "payment"
    APPROVAL = "approval"


class EscalationReason(StrEnum):
    CUSTOMER_REQUEST = "customer_request"
    LOW_CONFIDENCE = "low_confidence"
    REPEATED_TOOL_FAILURE = "repeated_tool_failure"
    PAYMENT_DISPUTE = "payment_dispute"
    POLICY_RISK = "policy_risk"


class StrictToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class DiscoverPlansInput(StrictToolInput):
    channel_id: UUID
    at: datetime
    criteria: dict[
        Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,79}$")],
        Annotated[str, Field(max_length=160)],
    ] = Field(default_factory=dict, max_length=32)


class SlotAvailabilityInput(StrictToolInput):
    channel_id: UUID
    starts_at: datetime
    ends_at: datetime


class CaptureRequirementsInput(StrictToolInput):
    campaign_type: Annotated[str, Field(min_length=1, max_length=80)]
    channel_ids: tuple[UUID, ...] = Field(min_length=1, max_length=20)
    preferred_start: datetime | None = None
    preferred_end: datetime | None = None
    budget_minor_units: Annotated[int, Field(gt=0)] | None = None
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    content_format: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    notes: Annotated[str, Field(max_length=1000)] | None = None

    @model_validator(mode="after")
    def validate_requirement_pairing(self) -> "CaptureRequirementsInput":
        if (self.budget_minor_units is None) != (self.currency is None):
            raise ValueError("budget and currency must be supplied together")
        if (
            self.preferred_start
            and self.preferred_end
            and self.preferred_start >= self.preferred_end
        ):
            raise ValueError("preferred campaign interval is invalid")
        return self


class DraftQuotationInput(StrictToolInput):
    requirement_id: UUID
    plan_version_ids: tuple[UUID, ...] = Field(min_length=1, max_length=20)
    discount_request_id: UUID | None = None
    expires_at: datetime


class RequestSlotHoldInput(StrictToolInput):
    slot_id: UUID
    requirement_id: UUID


class RequestDiscountInput(StrictToolInput):
    requirement_id: UUID
    requested_minor_units: Annotated[int, Field(gt=0)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class AttachReceiptInput(StrictToolInput):
    order_id: UUID
    upload_reference: UUID


class StatusLookupInput(StrictToolInput):
    kind: StatusKind
    aggregate_id: UUID


class EscalateInput(StrictToolInput):
    reason: EscalationReason


ToolInput = (
    DiscoverPlansInput
    | SlotAvailabilityInput
    | CaptureRequirementsInput
    | DraftQuotationInput
    | RequestSlotHoldInput
    | RequestDiscountInput
    | AttachReceiptInput
    | StatusLookupInput
    | EscalateInput
)


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    tool: ToolName
    data: JsonValue
    authoritative_source: str = "application_service"


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    principal: Principal
    organization_id: UUID
    conversation_id: UUID
    conversation_version: int
    workflow_id: UUID
    workflow_version: int
    tool_step: int
    now: datetime

    @property
    def idempotency_key(self) -> str:
        return f"ai:{self.workflow_id}:{self.tool_step}"

    @property
    def correlation_id(self) -> str:
        return f"ai-workflow:{self.workflow_id}"


class ToolScopeAuthorizer(Protocol):
    async def authorize_tool(self, context: ToolExecutionContext) -> None: ...


class ReceiptUploadResolver(Protocol):
    """Trusted upload boundary; bytes never enter model or checkpoint state."""

    async def resolve(self, organization_id: UUID, upload_reference: UUID) -> tuple[str, bytes]: ...


class ApplicationServiceToolGateway:
    def __init__(
        self,
        catalog: CatalogService,
        inventory: InventoryService,
        commercial: CommercialService,
        inbox: InboxService,
        uploads: ReceiptUploadResolver,
    ) -> None:
        self._catalog = catalog
        self._inventory = inventory
        self._commercial = commercial
        self._inbox = inbox
        self._uploads = uploads

    async def discover_plans(
        self, ctx: ToolExecutionContext, args: DiscoverPlansInput
    ) -> JsonValue:
        plans = await self._catalog.eligible(ctx.principal, args.channel_id, args.at, args.criteria)
        return _json_value(plans)

    async def slot_availability(
        self, ctx: ToolExecutionContext, args: SlotAvailabilityInput
    ) -> JsonValue:
        slots = await self._inventory.availability(
            ctx.principal, args.channel_id, args.starts_at, args.ends_at
        )
        return _json_value(slots)

    async def capture_requirements(
        self, ctx: ToolExecutionContext, args: CaptureRequirementsInput
    ) -> JsonValue:
        requirement = await self._commercial.capture_requirement(
            ctx.principal,
            ctx.conversation_id,
            args.model_dump(mode="json", exclude_none=True),
            ctx.idempotency_key,
        )
        return _json_value(requirement)

    async def draft_quotation(
        self, ctx: ToolExecutionContext, args: DraftQuotationInput
    ) -> JsonValue:
        quotation = await self._commercial.create_quotation(
            ctx.principal,
            args.requirement_id,
            args.plan_version_ids,
            args.discount_request_id,
            args.expires_at,
            ctx.idempotency_key,
        )
        return _json_value(quotation)

    async def request_slot_hold(
        self, ctx: ToolExecutionContext, args: RequestSlotHoldInput
    ) -> JsonValue:
        hold = await self._inventory.hold(
            ctx.principal,
            args.slot_id,
            args.requirement_id,
            ctx.idempotency_key,
            ctx.correlation_id,
        )
        return _json_value(hold)

    async def request_discount(
        self, ctx: ToolExecutionContext, args: RequestDiscountInput
    ) -> JsonValue:
        request = await self._commercial.request_discount(
            ctx.principal,
            args.requirement_id,
            args.requested_minor_units,
            args.currency,
            args.reason,
            ctx.idempotency_key,
        )
        return _json_value(request)

    async def attach_receipt(
        self, ctx: ToolExecutionContext, args: AttachReceiptInput
    ) -> JsonValue:
        content_type, data = await self._uploads.resolve(ctx.organization_id, args.upload_reference)
        receipt = await self._commercial.submit_receipt(
            ctx.principal, args.order_id, content_type, data, ctx.idempotency_key
        )
        return _json_value(receipt)

    async def lookup_status(self, ctx: ToolExecutionContext, args: StatusLookupInput) -> JsonValue:
        values: tuple[OrderView | ReceiptView | ChannelApprovalView, ...]
        if args.kind is StatusKind.ORDER:
            values = await self._commercial.list_orders(ctx.principal)
        elif args.kind is StatusKind.PAYMENT:
            values = await self._commercial.list_receipts(ctx.principal, awaiting_only=False)
        else:
            values = await self._commercial.list_approvals(ctx.principal)
        match = next((value for value in values if value.id == args.aggregate_id), None)
        if match is None:
            raise ApplicationError("STATUS_NOT_FOUND", "The requested status was not found.", 404)
        return _json_value(match)

    async def escalate(self, ctx: ToolExecutionContext, args: EscalateInput) -> JsonValue:
        result = await self._inbox.takeover(ctx.principal, ctx.conversation_id, ctx.correlation_id)
        payload = _json_value(result)
        assert isinstance(payload, dict)
        payload["reason"] = args.reason.value
        return payload


class NarrowToolExecutor:
    """Authenticates scope, validates arguments, then invokes one fixed gateway method."""

    _SCHEMAS: dict[ToolName, type[StrictToolInput]] = {
        ToolName.DISCOVER_PLANS: DiscoverPlansInput,
        ToolName.SLOT_AVAILABILITY: SlotAvailabilityInput,
        ToolName.CAPTURE_REQUIREMENTS: CaptureRequirementsInput,
        ToolName.DRAFT_QUOTATION: DraftQuotationInput,
        ToolName.REQUEST_SLOT_HOLD: RequestSlotHoldInput,
        ToolName.REQUEST_DISCOUNT: RequestDiscountInput,
        ToolName.ATTACH_RECEIPT: AttachReceiptInput,
        ToolName.LOOKUP_STATUS: StatusLookupInput,
        ToolName.ESCALATE: EscalateInput,
    }

    def __init__(self, scope: ToolScopeAuthorizer, gateway: "ToolGateway") -> None:
        self._scope = scope
        self._gateway = gateway

    async def execute(
        self, tool: ToolName, raw_arguments: dict[str, JsonValue], ctx: ToolExecutionContext
    ) -> ToolResult:
        self._authenticate(ctx)
        await self._scope.authorize_tool(ctx)
        validate_tool_payload(raw_arguments)
        schema = self._SCHEMAS[tool]
        args = schema.model_validate_json(json.dumps(raw_arguments, separators=(",", ":")))

        if tool is ToolName.DISCOVER_PLANS:
            data = await self._gateway.discover_plans(ctx, _typed(args, DiscoverPlansInput))
        elif tool is ToolName.SLOT_AVAILABILITY:
            data = await self._gateway.slot_availability(ctx, _typed(args, SlotAvailabilityInput))
        elif tool is ToolName.CAPTURE_REQUIREMENTS:
            data = await self._gateway.capture_requirements(
                ctx, _typed(args, CaptureRequirementsInput)
            )
        elif tool is ToolName.DRAFT_QUOTATION:
            data = await self._gateway.draft_quotation(ctx, _typed(args, DraftQuotationInput))
        elif tool is ToolName.REQUEST_SLOT_HOLD:
            data = await self._gateway.request_slot_hold(ctx, _typed(args, RequestSlotHoldInput))
        elif tool is ToolName.REQUEST_DISCOUNT:
            data = await self._gateway.request_discount(ctx, _typed(args, RequestDiscountInput))
        elif tool is ToolName.ATTACH_RECEIPT:
            data = await self._gateway.attach_receipt(ctx, _typed(args, AttachReceiptInput))
        elif tool is ToolName.LOOKUP_STATUS:
            data = await self._gateway.lookup_status(ctx, _typed(args, StatusLookupInput))
        else:
            data = await self._gateway.escalate(ctx, _typed(args, EscalateInput))
        return ToolResult(tool=tool, data=data)

    def _authenticate(self, ctx: ToolExecutionContext) -> None:
        if (
            ctx.principal.organization_id != ctx.organization_id
            or ctx.principal.expires_at <= ctx.now
        ):
            raise ApplicationError(
                "AI_TOOL_UNAUTHORIZED", "The AI tool request is unauthorized.", 401
            )
        if ctx.workflow_version <= 0 or ctx.conversation_version <= 0:
            raise ApplicationError("AI_TOOL_SCOPE_INVALID", "The AI tool scope is invalid.", 409)


ToolInputT = TypeVar("ToolInputT", bound=StrictToolInput)


def _typed(value: StrictToolInput, expected: type[ToolInputT]) -> ToolInputT:
    if not isinstance(value, expected):
        raise TypeError("validated tool input type mismatch")
    return value


def _json_value(value: object) -> JsonValue:
    serializable = (
        [asdict(item) for item in value] if isinstance(value, tuple) else asdict(cast("Any", value))
    )
    return cast(JsonValue, json.loads(json.dumps(serializable, default=str, ensure_ascii=False)))


class ToolGateway(Protocol):
    async def discover_plans(
        self, ctx: ToolExecutionContext, args: DiscoverPlansInput
    ) -> JsonValue: ...

    async def slot_availability(
        self, ctx: ToolExecutionContext, args: SlotAvailabilityInput
    ) -> JsonValue: ...

    async def capture_requirements(
        self, ctx: ToolExecutionContext, args: CaptureRequirementsInput
    ) -> JsonValue: ...

    async def draft_quotation(
        self, ctx: ToolExecutionContext, args: DraftQuotationInput
    ) -> JsonValue: ...

    async def request_slot_hold(
        self, ctx: ToolExecutionContext, args: RequestSlotHoldInput
    ) -> JsonValue: ...

    async def request_discount(
        self, ctx: ToolExecutionContext, args: RequestDiscountInput
    ) -> JsonValue: ...

    async def attach_receipt(
        self, ctx: ToolExecutionContext, args: AttachReceiptInput
    ) -> JsonValue: ...

    async def lookup_status(
        self, ctx: ToolExecutionContext, args: StatusLookupInput
    ) -> JsonValue: ...

    async def escalate(self, ctx: ToolExecutionContext, args: EscalateInput) -> JsonValue: ...


_SENSITIVE_TOOL_KEYS = (
    "authorization",
    "credential",
    "object_key",
    "raw_receipt",
    "receipt_image",
    "secret",
    "signed_url",
    "token",
)
_SENSITIVE_TOOL_VALUES = (
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)^data:image/[^;]+;base64,"),
)


def validate_tool_payload(arguments: dict[str, JsonValue]) -> None:
    serialized = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    if len(serialized) > 16_000:
        raise ValueError("tool arguments exceed the workflow limit")

    def inspect(value: JsonValue) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if any(marker in key.lower() for marker in _SENSITIVE_TOOL_KEYS):
                    raise ValueError("sensitive fields are forbidden in tool arguments")
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)
        elif isinstance(value, str) and any(
            pattern.search(value) for pattern in _SENSITIVE_TOOL_VALUES
        ):
            raise ValueError("sensitive values are forbidden in tool arguments")

    inspect(arguments)
