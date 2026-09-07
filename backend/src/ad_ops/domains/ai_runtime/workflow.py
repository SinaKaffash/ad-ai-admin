"""Resumable LangGraph orchestration with explicit, non-authoritative state."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Protocol, TypedDict, cast
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from ad_ops.domains.ai_runtime.tools import (
    EscalationReason,
    NarrowToolExecutor,
    ToolExecutionContext,
    ToolName,
    validate_tool_payload,
)
from ad_ops.domains.identity.entities import Principal
from ad_ops.shared.errors import ApplicationError


class WorkflowStage(StrEnum):
    READY = "READY"
    EXECUTING_TOOL = "EXECUTING_TOOL"
    AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
    AWAITING_FINANCE = "AWAITING_FINANCE"
    AWAITING_MANAGER = "AWAITING_MANAGER"
    ESCALATING = "ESCALATING"
    ESCALATED = "ESCALATED"
    COMPLETED = "COMPLETED"


class WorkflowStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    ESCALATED = "ESCALATED"
    CANCELLED = "CANCELLED"


class ResumeClaimStatus(StrEnum):
    CLAIMED = "CLAIMED"
    DUPLICATE = "DUPLICATE"


class WorkflowGraphState(TypedDict):
    organization_id: str
    conversation_id: str
    conversation_version: int
    workflow_id: str
    workflow_version: int
    stage: str
    status: str
    confidence: float
    pending_tool: str | None
    tool_arguments: dict[str, JsonValue]
    last_tool: str | None
    last_result: JsonValue
    last_error_code: str | None
    tool_steps: int
    failure_count: int
    max_tool_steps: int
    processed_resume_events: tuple[str, ...]


class WorkflowStart(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    conversation_id: UUID
    conversation_version: Annotated[int, Field(gt=0)]
    confidence: Annotated[float, Field(ge=0, le=1)]
    requested_tool: ToolName | None = None
    tool_arguments: dict[str, JsonValue] = Field(default_factory=dict)
    max_tool_steps: Annotated[int, Field(ge=1, le=12)] = 8

    def model_post_init(self, __context: object) -> None:
        validate_tool_payload(self.tool_arguments)
        if self.requested_tool is None and self.tool_arguments:
            raise ValueError("tool arguments require a requested tool")


class WorkflowResume(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    workflow_id: UUID
    resume_event_id: UUID
    expected_workflow_version: Annotated[int, Field(gt=0)]
    conversation_version: Annotated[int, Field(gt=0)]
    next_tool: ToolName
    tool_arguments: dict[str, JsonValue] = Field(default_factory=dict)

    def model_post_init(self, __context: object) -> None:
        validate_tool_payload(self.tool_arguments)


class ResumePayload(WorkflowResume):
    pass


@dataclass(frozen=True, slots=True)
class WorkflowRecord:
    id: UUID
    organization_id: UUID
    conversation_id: UUID
    conversation_version: int
    workflow_version: int
    thread_id: str
    stage: WorkflowStage
    status: WorkflowStatus


@dataclass(frozen=True, slots=True)
class ResumeClaim:
    status: ResumeClaimStatus
    workflow: WorkflowRecord


class WorkflowView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    workflow_id: UUID
    workflow_version: int
    conversation_version: int
    stage: WorkflowStage
    status: WorkflowStatus
    last_tool: ToolName | None
    last_result: JsonValue
    last_error_code: str | None
    duplicate_event: bool = False
    autonomous_send_enabled: bool = False


class WorkflowRepository(Protocol):
    async def create(
        self,
        principal: Principal,
        workflow_id: UUID,
        conversation_id: UUID,
        conversation_version: int,
    ) -> WorkflowRecord: ...

    async def claim_resume(
        self, principal: Principal, request: WorkflowResume, payload_sha256: str
    ) -> ResumeClaim: ...

    async def mark_resume_applied(self, workflow_id: UUID, resume_event_id: UUID) -> None: ...

    async def sync_state(
        self,
        workflow_id: UUID,
        workflow_version: int,
        stage: WorkflowStage,
        status: WorkflowStatus,
        checkpoint_id: str | None,
        last_error_code: str | None,
    ) -> None: ...

    async def authorize_tool(self, context: ToolExecutionContext) -> None: ...


@dataclass(frozen=True, slots=True)
class GraphRuntimeContext:
    principal: Principal


Route = Literal["execute", "wait", "escalate", "finish"]
Clock = Callable[[], datetime]


class ConversationWorkflow:
    """Coordinates checkpoints and resume idempotency around the compiled graph."""

    def __init__(
        self,
        repository: WorkflowRepository,
        tools: NarrowToolExecutor,
        checkpointer: BaseCheckpointSaver[str],
        *,
        low_confidence_threshold: float = 0.55,
        max_failures: int = 3,
        clock: Clock | None = None,
    ) -> None:
        self._repository = repository
        self._tools = tools
        self._low_confidence = low_confidence_threshold
        self._max_failures = max_failures
        self._clock = clock or (lambda: datetime.now(UTC))
        self._graph = self._build_graph(checkpointer)

    async def start(self, principal: Principal, request: WorkflowStart) -> WorkflowView:
        workflow_id = uuid4()
        record = await self._repository.create(
            principal, workflow_id, request.conversation_id, request.conversation_version
        )
        state = WorkflowGraphState(
            organization_id=str(principal.organization_id),
            conversation_id=str(request.conversation_id),
            conversation_version=request.conversation_version,
            workflow_id=str(workflow_id),
            workflow_version=record.workflow_version,
            stage=WorkflowStage.READY.value,
            status=WorkflowStatus.ACTIVE.value,
            confidence=request.confidence,
            pending_tool=request.requested_tool.value if request.requested_tool else None,
            tool_arguments=request.tool_arguments,
            last_tool=None,
            last_result=None,
            last_error_code=None,
            tool_steps=0,
            failure_count=0,
            max_tool_steps=request.max_tool_steps,
            processed_resume_events=(),
        )
        config = self._config(record.thread_id)
        await self._graph.ainvoke(
            state, config=config, context=GraphRuntimeContext(principal), version="v1"
        )
        return await self._sync_and_view(record, duplicate=False)

    async def resume(self, principal: Principal, request: WorkflowResume) -> WorkflowView:
        payload_hash = hashlib.sha256(
            request.model_dump_json(exclude={"expected_workflow_version"}).encode()
        ).hexdigest()
        claim = await self._repository.claim_resume(principal, request, payload_hash)
        config = self._config(claim.workflow.thread_id)
        snapshot = await self._graph.aget_state(config)
        values = cast(WorkflowGraphState, snapshot.values)
        event_id = str(request.resume_event_id)
        if claim.status is ResumeClaimStatus.DUPLICATE or event_id in values.get(
            "processed_resume_events", ()
        ):
            view = await self._sync_and_view(claim.workflow, duplicate=True)
            await self._repository.mark_resume_applied(request.workflow_id, request.resume_event_id)
            return view

        payload = ResumePayload(
            **request.model_dump(exclude={"expected_workflow_version"}),
            expected_workflow_version=claim.workflow.workflow_version - 1,
        ).model_dump(mode="json")
        resume_command: Command[object] = Command(resume=payload)
        await self._graph.ainvoke(
            resume_command,
            config=config,
            context=GraphRuntimeContext(principal),
            version="v1",
        )
        refreshed = WorkflowRecord(
            id=claim.workflow.id,
            organization_id=claim.workflow.organization_id,
            conversation_id=claim.workflow.conversation_id,
            conversation_version=request.conversation_version,
            workflow_version=claim.workflow.workflow_version,
            thread_id=claim.workflow.thread_id,
            stage=claim.workflow.stage,
            status=claim.workflow.status,
        )
        view = await self._sync_and_view(refreshed, duplicate=False)
        await self._repository.mark_resume_applied(request.workflow_id, request.resume_event_id)
        return view

    def _build_graph(
        self, checkpointer: BaseCheckpointSaver[str]
    ) -> CompiledStateGraph[
        WorkflowGraphState, GraphRuntimeContext, WorkflowGraphState, WorkflowGraphState
    ]:
        builder = StateGraph(WorkflowGraphState, context_schema=GraphRuntimeContext)
        builder.add_node("prepare", self._prepare)
        builder.add_node("execute_tool", self._execute_tool)
        builder.add_node("prepare_escalation", self._prepare_escalation)
        builder.add_node("wait_for_input", self._wait_for_input)
        builder.add_edge(START, "prepare")
        builder.add_conditional_edges(
            "prepare",
            self._route_prepare,
            {"execute": "execute_tool", "wait": "wait_for_input", "escalate": "prepare_escalation"},
        )
        builder.add_conditional_edges(
            "execute_tool",
            self._route_after_tool,
            {
                "wait": "wait_for_input",
                "escalate": "prepare_escalation",
                "finish": END,
            },
        )
        builder.add_edge("prepare_escalation", "execute_tool")
        builder.add_edge("wait_for_input", "prepare")
        return cast(
            CompiledStateGraph[
                WorkflowGraphState,
                GraphRuntimeContext,
                WorkflowGraphState,
                WorkflowGraphState,
            ],
            builder.compile(checkpointer=checkpointer, name="ad-sales-conversation"),
        )

    def _prepare(
        self, state: WorkflowGraphState, runtime: Runtime[GraphRuntimeContext]
    ) -> dict[str, object]:
        self._validate_runtime_scope(state, runtime.context.principal)
        if state["confidence"] < self._low_confidence:
            return {
                "pending_tool": ToolName.ESCALATE.value,
                "tool_arguments": {"reason": EscalationReason.LOW_CONFIDENCE.value},
                "stage": WorkflowStage.ESCALATING.value,
            }
        if state["tool_steps"] >= state["max_tool_steps"]:
            return {
                "pending_tool": ToolName.ESCALATE.value,
                "tool_arguments": {"reason": EscalationReason.REPEATED_TOOL_FAILURE.value},
                "stage": WorkflowStage.ESCALATING.value,
            }
        if state["pending_tool"] is None:
            return {
                "stage": WorkflowStage.AWAITING_CUSTOMER.value,
                "status": WorkflowStatus.PAUSED.value,
            }
        return {
            "stage": WorkflowStage.EXECUTING_TOOL.value,
            "status": WorkflowStatus.ACTIVE.value,
        }

    def _route_prepare(self, state: WorkflowGraphState) -> Route:
        if state["pending_tool"] == ToolName.ESCALATE.value:
            return "execute"
        if state["pending_tool"] is not None:
            return "execute"
        return "wait"

    async def _execute_tool(
        self, state: WorkflowGraphState, runtime: Runtime[GraphRuntimeContext]
    ) -> dict[str, object]:
        self._validate_runtime_scope(state, runtime.context.principal)
        pending = state["pending_tool"]
        if pending is None:
            raise ApplicationError("AI_WORKFLOW_TOOL_MISSING", "No workflow tool is pending.", 409)
        tool = ToolName(pending)
        step = state["tool_steps"] + 1
        ctx = ToolExecutionContext(
            principal=runtime.context.principal,
            organization_id=UUID(state["organization_id"]),
            conversation_id=UUID(state["conversation_id"]),
            conversation_version=state["conversation_version"],
            workflow_id=UUID(state["workflow_id"]),
            workflow_version=state["workflow_version"],
            tool_step=step,
            now=self._clock(),
        )
        try:
            result = await self._tools.execute(tool, state["tool_arguments"], ctx)
        except (ApplicationError, ValidationError, ValueError) as exc:
            code = exc.code if isinstance(exc, ApplicationError) else "AI_TOOL_INPUT_REJECTED"
            if tool is ToolName.ESCALATE:
                return {
                    "last_tool": tool.value,
                    "last_result": None,
                    "last_error_code": code,
                    "pending_tool": None,
                    "tool_arguments": {},
                    "tool_steps": step,
                    "failure_count": state["failure_count"] + 1,
                    "stage": WorkflowStage.ESCALATED.value,
                    "status": WorkflowStatus.ESCALATED.value,
                }
            return {
                "last_tool": tool.value,
                "last_result": None,
                "last_error_code": code,
                "pending_tool": None,
                "tool_arguments": {},
                "tool_steps": step,
                "failure_count": state["failure_count"] + 1,
                "stage": WorkflowStage.AWAITING_CUSTOMER.value,
                "status": WorkflowStatus.PAUSED.value,
            }
        stage, status = _stage_after_success(tool, result.data, state["tool_arguments"])
        return {
            "last_tool": tool.value,
            "last_result": result.data,
            "last_error_code": None,
            "pending_tool": None,
            "tool_arguments": {},
            "tool_steps": step,
            "failure_count": 0,
            "stage": stage.value,
            "status": status.value,
        }

    def _route_after_tool(self, state: WorkflowGraphState) -> Route:
        if state["last_error_code"] is not None:
            if state["last_tool"] == ToolName.ESCALATE.value:
                return "finish"
            if (
                state["failure_count"] >= self._max_failures
                or state["tool_steps"] >= state["max_tool_steps"]
            ):
                return "escalate"
            return "wait"
        if state["stage"] in {WorkflowStage.COMPLETED.value, WorkflowStage.ESCALATED.value}:
            return "finish"
        return "wait"

    def _prepare_escalation(self, state: WorkflowGraphState) -> dict[str, object]:
        return {
            "pending_tool": ToolName.ESCALATE.value,
            "tool_arguments": {"reason": EscalationReason.REPEATED_TOOL_FAILURE.value},
            "stage": WorkflowStage.ESCALATING.value,
            "status": WorkflowStatus.ACTIVE.value,
        }

    def _wait_for_input(self, state: WorkflowGraphState) -> dict[str, object]:
        resumed = interrupt(
            {
                "stage": state["stage"],
                "workflow_version": state["workflow_version"],
                "conversation_version": state["conversation_version"],
            }
        )
        payload = ResumePayload.model_validate_json(json.dumps(resumed, separators=(",", ":")))
        if str(payload.workflow_id) != state["workflow_id"]:
            raise ApplicationError("AI_WORKFLOW_SCOPE_MISMATCH", "Workflow scope mismatch.", 409)
        return {
            "workflow_version": payload.expected_workflow_version + 1,
            "conversation_version": payload.conversation_version,
            "pending_tool": payload.next_tool.value,
            "tool_arguments": payload.tool_arguments,
            "processed_resume_events": (
                *state["processed_resume_events"][-31:],
                str(payload.resume_event_id),
            ),
            "stage": WorkflowStage.READY.value,
            "status": WorkflowStatus.ACTIVE.value,
        }

    def _validate_runtime_scope(self, state: WorkflowGraphState, principal: Principal) -> None:
        if str(principal.organization_id) != state["organization_id"]:
            raise ApplicationError("AI_WORKFLOW_SCOPE_MISMATCH", "Workflow scope mismatch.", 409)

    async def _sync_and_view(self, record: WorkflowRecord, *, duplicate: bool) -> WorkflowView:
        config = self._config(record.thread_id)
        snapshot = await self._graph.aget_state(config)
        values = cast(WorkflowGraphState, snapshot.values)
        checkpoint_id = cast(
            str | None, snapshot.config.get("configurable", {}).get("checkpoint_id")
        )
        await self._repository.sync_state(
            record.id,
            values["workflow_version"],
            WorkflowStage(values["stage"]),
            WorkflowStatus(values["status"]),
            checkpoint_id,
            values["last_error_code"],
        )
        return self._view(values, duplicate=duplicate)

    def _view(self, state: WorkflowGraphState, *, duplicate: bool) -> WorkflowView:
        last_tool = ToolName(state["last_tool"]) if state["last_tool"] else None
        return WorkflowView(
            workflow_id=UUID(state["workflow_id"]),
            workflow_version=state["workflow_version"],
            conversation_version=state["conversation_version"],
            stage=WorkflowStage(state["stage"]),
            status=WorkflowStatus(state["status"]),
            last_tool=last_tool,
            last_result=state["last_result"],
            last_error_code=state["last_error_code"],
            duplicate_event=duplicate,
        )

    def _config(self, thread_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": thread_id}}


def _stage_after_success(
    tool: ToolName, result: JsonValue, arguments: dict[str, JsonValue]
) -> tuple[WorkflowStage, WorkflowStatus]:
    if tool is ToolName.REQUEST_DISCOUNT:
        return WorkflowStage.AWAITING_MANAGER, WorkflowStatus.PAUSED
    if tool is ToolName.ATTACH_RECEIPT:
        return WorkflowStage.AWAITING_FINANCE, WorkflowStatus.PAUSED
    if tool is ToolName.ESCALATE:
        return WorkflowStage.ESCALATED, WorkflowStatus.ESCALATED
    if tool is ToolName.LOOKUP_STATUS:
        live_state = result.get("state") if isinstance(result, dict) else None
        kind = arguments.get("kind")
        if kind == "payment" and live_state == "AWAITING_REVIEW":
            return WorkflowStage.AWAITING_FINANCE, WorkflowStatus.PAUSED
        if kind == "approval" and live_state == "PENDING":
            return WorkflowStage.AWAITING_MANAGER, WorkflowStatus.PAUSED
        if kind == "order":
            if live_state == "AWAITING_RECEIPT":
                return WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED
            if live_state == "PAYMENT_REVIEW":
                return WorkflowStage.AWAITING_FINANCE, WorkflowStatus.PAUSED
            if live_state in {"PAID_PENDING_APPROVAL", "PARTIALLY_APPROVED"}:
                return WorkflowStage.AWAITING_MANAGER, WorkflowStatus.PAUSED
        return WorkflowStage.COMPLETED, WorkflowStatus.COMPLETED
    return WorkflowStage.AWAITING_CUSTOMER, WorkflowStatus.PAUSED
