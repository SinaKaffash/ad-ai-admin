from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import JsonValue, ValidationError

from ad_ops.domains.ai_runtime.tools import (
    AttachReceiptInput,
    CaptureRequirementsInput,
    DiscoverPlansInput,
    DraftQuotationInput,
    EscalateInput,
    NarrowToolExecutor,
    RequestDiscountInput,
    RequestSlotHoldInput,
    SlotAvailabilityInput,
    StatusLookupInput,
    ToolExecutionContext,
    ToolName,
)
from ad_ops.domains.ai_runtime.workflow import (
    ConversationWorkflow,
    ResumeClaim,
    ResumeClaimStatus,
    WorkflowRecord,
    WorkflowResume,
    WorkflowStage,
    WorkflowStart,
    WorkflowStatus,
)
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.identity.entities import Principal
from ad_ops.shared.errors import ApplicationError

NOW = datetime(2026, 9, 7, tzinfo=UTC)


def actor(organization_id: UUID | None = None) -> Principal:
    return Principal(
        session_id=uuid4(),
        organization_id=organization_id or uuid4(),
        organization_slug="example",
        organization_name="Example",
        user_id=uuid4(),
        email="operator@example.test",
        display_name="Operator",
        csrf_token_hash="hash",
        expires_at=NOW + timedelta(hours=1),
    )


class FakeWorkflowRepository:
    def __init__(self, organization_id: UUID, conversation_id: UUID, version: int = 4) -> None:
        self.organization_id = organization_id
        self.conversation_id = conversation_id
        self.conversation_version = version
        self.mode = ConversationMode.AI_DRAFT_ONLY
        self.allowed = True
        self.records: dict[UUID, WorkflowRecord] = {}
        self.events: dict[UUID, tuple[str, str]] = {}

    async def create(
        self,
        principal: Principal,
        workflow_id: UUID,
        conversation_id: UUID,
        conversation_version: int,
    ) -> WorkflowRecord:
        self._scope(principal, conversation_id, conversation_version)
        record = WorkflowRecord(
            workflow_id,
            self.organization_id,
            conversation_id,
            conversation_version,
            1,
            str(workflow_id),
            WorkflowStage.READY,
            WorkflowStatus.ACTIVE,
        )
        self.records[workflow_id] = record
        return record

    async def claim_resume(
        self, principal: Principal, request: WorkflowResume, payload_sha256: str
    ) -> ResumeClaim:
        self._scope(principal, self.conversation_id, request.conversation_version)
        record = self.records[request.workflow_id]
        previous = self.events.get(request.resume_event_id)
        if previous:
            if previous[0] != payload_sha256:
                raise ApplicationError("IDEMPOTENCY_KEY_REUSED", "reused", 409)
            status = (
                ResumeClaimStatus.DUPLICATE
                if previous[1] == "APPLIED"
                else ResumeClaimStatus.CLAIMED
            )
            return ResumeClaim(status, record)
        if record.workflow_version != request.expected_workflow_version:
            raise ApplicationError("AI_WORKFLOW_STALE", "stale", 409)
        record = replace(record, workflow_version=record.workflow_version + 1)
        self.records[record.id] = record
        self.events[request.resume_event_id] = (payload_sha256, "CLAIMED")
        return ResumeClaim(ResumeClaimStatus.CLAIMED, record)

    async def mark_resume_applied(self, workflow_id: UUID, resume_event_id: UUID) -> None:
        digest, _ = self.events[resume_event_id]
        self.events[resume_event_id] = (digest, "APPLIED")

    async def sync_state(
        self,
        workflow_id: UUID,
        workflow_version: int,
        stage: WorkflowStage,
        status: WorkflowStatus,
        checkpoint_id: str | None,
        last_error_code: str | None,
    ) -> None:
        record = self.records[workflow_id]
        if record.workflow_version != workflow_version:
            raise ApplicationError("AI_WORKFLOW_STALE", "stale", 409)
        self.records[workflow_id] = replace(record, stage=stage, status=status)

    async def authorize_tool(self, context: ToolExecutionContext) -> None:
        if not self.allowed:
            raise ApplicationError("PERMISSION_DENIED", "denied", 403)
        self._scope(context.principal, context.conversation_id, context.conversation_version)
        record = self.records[context.workflow_id]
        if record.workflow_version != context.workflow_version:
            raise ApplicationError("AI_TOOL_SCOPE_STALE", "stale", 409)

    def _scope(
        self, principal: Principal, conversation_id: UUID, conversation_version: int
    ) -> None:
        if principal.organization_id != self.organization_id:
            raise ApplicationError("AI_WORKFLOW_UNAUTHORIZED", "unauthorized", 401)
        if conversation_id != self.conversation_id:
            raise ApplicationError("CONVERSATION_NOT_FOUND", "missing", 404)
        if self.mode is not ConversationMode.AI_DRAFT_ONLY:
            raise ApplicationError("AI_WORKFLOW_HUMAN_CONTROLLED", "human", 409)
        if conversation_version != self.conversation_version:
            raise ApplicationError("AI_WORKFLOW_STALE", "stale", 409)


class FakeToolGateway:
    def __init__(self) -> None:
        self.calls: list[ToolName] = []
        self.failures_remaining = 0
        self.result_state = "AUTHORITATIVE"

    def _result(self, tool: ToolName) -> JsonValue:
        self.calls.append(tool)
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise ApplicationError("SYNTHETIC_TOOL_FAILURE", "failed", 409)
        return {"id": str(uuid4()), "state": self.result_state}

    async def discover_plans(
        self, ctx: ToolExecutionContext, args: DiscoverPlansInput
    ) -> JsonValue:
        return self._result(ToolName.DISCOVER_PLANS)

    async def slot_availability(
        self, ctx: ToolExecutionContext, args: SlotAvailabilityInput
    ) -> JsonValue:
        return self._result(ToolName.SLOT_AVAILABILITY)

    async def capture_requirements(
        self, ctx: ToolExecutionContext, args: CaptureRequirementsInput
    ) -> JsonValue:
        return self._result(ToolName.CAPTURE_REQUIREMENTS)

    async def draft_quotation(
        self, ctx: ToolExecutionContext, args: DraftQuotationInput
    ) -> JsonValue:
        return self._result(ToolName.DRAFT_QUOTATION)

    async def request_slot_hold(
        self, ctx: ToolExecutionContext, args: RequestSlotHoldInput
    ) -> JsonValue:
        return self._result(ToolName.REQUEST_SLOT_HOLD)

    async def request_discount(
        self, ctx: ToolExecutionContext, args: RequestDiscountInput
    ) -> JsonValue:
        return self._result(ToolName.REQUEST_DISCOUNT)

    async def attach_receipt(
        self, ctx: ToolExecutionContext, args: AttachReceiptInput
    ) -> JsonValue:
        return self._result(ToolName.ATTACH_RECEIPT)

    async def lookup_status(self, ctx: ToolExecutionContext, args: StatusLookupInput) -> JsonValue:
        return self._result(ToolName.LOOKUP_STATUS)

    async def escalate(self, ctx: ToolExecutionContext, args: EscalateInput) -> JsonValue:
        return self._result(ToolName.ESCALATE)


def harness() -> tuple[
    Principal, UUID, FakeWorkflowRepository, FakeToolGateway, ConversationWorkflow
]:
    principal = actor()
    conversation_id = uuid4()
    repository = FakeWorkflowRepository(principal.organization_id, conversation_id)
    gateway = FakeToolGateway()
    executor = NarrowToolExecutor(repository, gateway)
    workflow = ConversationWorkflow(
        repository,
        executor,
        InMemorySaver(),
        clock=lambda: NOW,
    )
    return principal, conversation_id, repository, gateway, workflow


def tool_arguments(tool: ToolName) -> dict[str, JsonValue]:
    if tool is ToolName.DISCOVER_PLANS:
        return {"channel_id": str(uuid4()), "at": NOW.isoformat()}
    if tool is ToolName.REQUEST_DISCOUNT:
        return {
            "requirement_id": str(uuid4()),
            "requested_minor_units": 1000,
            "currency": "IRR",
            "reason": "customer requested",
        }
    if tool is ToolName.SLOT_AVAILABILITY:
        return {
            "channel_id": str(uuid4()),
            "starts_at": NOW.isoformat(),
            "ends_at": (NOW + timedelta(hours=1)).isoformat(),
        }
    if tool is ToolName.CAPTURE_REQUIREMENTS:
        return {"campaign_type": "post", "channel_ids": [str(uuid4())]}
    if tool is ToolName.DRAFT_QUOTATION:
        return {
            "requirement_id": str(uuid4()),
            "plan_version_ids": [str(uuid4())],
            "expires_at": (NOW + timedelta(days=1)).isoformat(),
        }
    if tool is ToolName.REQUEST_SLOT_HOLD:
        return {"slot_id": str(uuid4()), "requirement_id": str(uuid4())}
    if tool is ToolName.ATTACH_RECEIPT:
        return {"order_id": str(uuid4()), "upload_reference": str(uuid4())}
    if tool is ToolName.LOOKUP_STATUS:
        return {"kind": "order", "aggregate_id": str(uuid4())}
    if tool is ToolName.ESCALATE:
        return {"reason": "customer_request"}
    raise AssertionError(f"missing fixture for {tool}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "stage", "status"),
    [
        (ToolName.DISCOVER_PLANS, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
        (ToolName.SLOT_AVAILABILITY, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
        (ToolName.CAPTURE_REQUIREMENTS, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
        (ToolName.DRAFT_QUOTATION, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
        (ToolName.REQUEST_SLOT_HOLD, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
        (ToolName.REQUEST_DISCOUNT, WorkflowStage.AWAITING_MANAGER, WorkflowStatus.PAUSED),
        (ToolName.ATTACH_RECEIPT, WorkflowStage.AWAITING_FINANCE, WorkflowStatus.PAUSED),
        (ToolName.LOOKUP_STATUS, WorkflowStage.COMPLETED, WorkflowStatus.COMPLETED),
        (ToolName.ESCALATE, WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED),
    ],
)
async def test_explicit_graph_transitions(
    tool: ToolName, stage: WorkflowStage, status: WorkflowStatus
) -> None:
    principal, conversation_id, _, gateway, workflow = harness()
    view = await workflow.start(
        principal,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=tool,
            tool_arguments=tool_arguments(tool),
        ),
    )
    assert view.stage is stage
    assert view.status is status
    assert view.autonomous_send_enabled is False
    assert gateway.calls == ([] if tool is ToolName.ESCALATE else [tool])


@pytest.mark.asyncio
async def test_pause_resume_and_duplicate_resume_event_are_idempotent() -> None:
    principal, conversation_id, repository, gateway, workflow = harness()
    initial = await workflow.start(
        principal,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.DISCOVER_PLANS,
            tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
        ),
    )
    event_id = uuid4()
    resume = WorkflowResume(
        workflow_id=initial.workflow_id,
        resume_event_id=event_id,
        expected_workflow_version=1,
        conversation_version=4,
        next_tool=ToolName.CAPTURE_REQUIREMENTS,
        tool_arguments={
            "campaign_type": "post",
            "channel_ids": [str(uuid4())],
            "currency": "IRR",
            "budget_minor_units": 5000,
        },
    )
    resumed = await workflow.resume(principal, resume)
    digest, _ = repository.events[event_id]
    repository.events[event_id] = (digest, "CLAIMED")  # crash after checkpoint, before apply mark
    duplicate = await workflow.resume(principal, resume)

    assert resumed.workflow_version == 2
    assert resumed.stage is WorkflowStage.AWAITING_CUSTOMER
    assert duplicate.duplicate_event is True
    assert gateway.calls.count(ToolName.CAPTURE_REQUIREMENTS) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "live_state", "expected_stage"),
    [
        ("payment", "AWAITING_REVIEW", WorkflowStage.AWAITING_FINANCE),
        ("approval", "PENDING", WorkflowStage.AWAITING_MANAGER),
        ("order", "AWAITING_RECEIPT", WorkflowStage.AWAITING_CUSTOMER),
    ],
)
async def test_live_status_controls_the_next_pause(
    kind: str, live_state: str, expected_stage: WorkflowStage
) -> None:
    principal, conversation_id, _, gateway, workflow = harness()
    gateway.result_state = live_state
    view = await workflow.start(
        principal,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.LOOKUP_STATUS,
            tool_arguments={"kind": kind, "aggregate_id": str(uuid4())},
        ),
    )
    assert view.stage is expected_stage
    assert view.status is WorkflowStatus.PAUSED


@pytest.mark.asyncio
async def test_stale_checkpoint_and_human_takeover_reject_resume() -> None:
    principal, conversation_id, repository, _, workflow = harness()
    initial = await workflow.start(
        principal,
        WorkflowStart(conversation_id=conversation_id, conversation_version=4, confidence=0.9),
    )
    stale = WorkflowResume(
        workflow_id=initial.workflow_id,
        resume_event_id=uuid4(),
        expected_workflow_version=99,
        conversation_version=4,
        next_tool=ToolName.DISCOVER_PLANS,
        tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
    )
    with pytest.raises(ApplicationError, match="stale") as caught:
        await workflow.resume(principal, stale)
    assert caught.value.code == "AI_WORKFLOW_STALE"

    repository.mode = ConversationMode.HUMAN_ACTIVE
    takeover_resume = stale.model_copy(
        update={"expected_workflow_version": 1, "resume_event_id": uuid4()}
    )
    with pytest.raises(ApplicationError, match="human") as takeover:
        await workflow.resume(principal, takeover_resume)
    assert takeover.value.code == "AI_WORKFLOW_HUMAN_CONTROLLED"


@pytest.mark.asyncio
async def test_tool_rejection_is_safe_and_price_cannot_be_selected_by_model() -> None:
    principal, conversation_id, repository, gateway, workflow = harness()
    repository.allowed = False
    view = await workflow.start(
        principal,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.DISCOVER_PLANS,
            tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
        ),
    )
    assert view.last_error_code == "PERMISSION_DENIED"
    assert view.status is WorkflowStatus.PAUSED
    assert gateway.calls == []

    principal, conversation_id, _, gateway, workflow = harness()
    expired = replace(principal, expires_at=NOW - timedelta(seconds=1))
    expired_view = await workflow.start(
        expired,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.DISCOVER_PLANS,
            tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
        ),
    )
    assert expired_view.last_error_code == "AI_TOOL_UNAUTHORIZED"
    assert gateway.calls == []

    with pytest.raises(ValidationError):
        DraftQuotationInput.model_validate_json(
            """{
              "requirement_id":"00000000-0000-0000-0000-000000000001",
              "plan_version_ids":["00000000-0000-0000-0000-000000000002"],
              "expires_at":"2026-09-08T00:00:00Z",
              "price_minor_units":1
            }"""
        )
    with pytest.raises(ValidationError):
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.ATTACH_RECEIPT,
            tool_arguments={"receipt_image": "data:image/png;base64,AAAA"},
        )


@pytest.mark.asyncio
async def test_low_confidence_and_repeated_failure_pause_without_human_takeover() -> None:
    principal, conversation_id, _, gateway, workflow = harness()
    low = await workflow.start(
        principal,
        WorkflowStart(conversation_id=conversation_id, conversation_version=4, confidence=0.2),
    )
    assert low.stage is WorkflowStage.AWAITING_CUSTOMER
    assert low.status is WorkflowStatus.PAUSED
    assert low.last_error_code == "AI_SAFE_FALLBACK_REQUIRED"
    assert gateway.calls == []

    principal, conversation_id, _, gateway, workflow = harness()
    gateway.failures_remaining = 3
    view = await workflow.start(
        principal,
        WorkflowStart(
            conversation_id=conversation_id,
            conversation_version=4,
            confidence=0.9,
            requested_tool=ToolName.DISCOVER_PLANS,
            tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
            max_tool_steps=5,
        ),
    )
    for expected_version in (1, 2):
        view = await workflow.resume(
            principal,
            WorkflowResume(
                workflow_id=view.workflow_id,
                resume_event_id=uuid4(),
                expected_workflow_version=expected_version,
                conversation_version=4,
                next_tool=ToolName.DISCOVER_PLANS,
                tool_arguments=tool_arguments(ToolName.DISCOVER_PLANS),
            ),
        )
    assert view.stage is WorkflowStage.AWAITING_CUSTOMER
    assert view.status is WorkflowStatus.PAUSED
    assert gateway.calls == [
        ToolName.DISCOVER_PLANS,
        ToolName.DISCOVER_PLANS,
        ToolName.DISCOVER_PLANS,
    ]
