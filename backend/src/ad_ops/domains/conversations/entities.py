from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class EventKind(StrEnum):
    CONNECTION_UPDATED = "CONNECTION_UPDATED"
    MESSAGE_NEW = "MESSAGE_NEW"
    MESSAGE_EDITED = "MESSAGE_EDITED"
    MESSAGES_DELETED = "MESSAGES_DELETED"


class ConversationMode(StrEnum):
    AI_ACTIVE = "AI_ACTIVE"
    AI_DRAFT_ONLY = "AI_DRAFT_ONLY"
    HUMAN_ACTIVE = "HUMAN_ACTIVE"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"


@dataclass(frozen=True, slots=True)
class ConnectionChanged:
    external_connection_id: str
    business_user_id: int
    user_chat_id: int
    connected_at: datetime
    can_reply: bool
    is_enabled: bool


@dataclass(frozen=True, slots=True)
class MessageChanged:
    external_connection_id: str
    external_chat_id: int
    chat_type: str
    external_message_id: int
    occurred_at: datetime
    text: str | None
    content_type: str
    is_edit: bool
    external_sender_id: int | None
    sent_by_business_bot: bool
    sender_display_name: str | None
    media_file_id: str | None = None


@dataclass(frozen=True, slots=True)
class MessagesDeleted:
    external_connection_id: str
    external_chat_id: int
    chat_type: str
    external_message_ids: tuple[int, ...]


NormalizedEvent = ConnectionChanged | MessageChanged | MessagesDeleted


@dataclass(frozen=True, slots=True)
class NormalizedUpdate:
    update_id: int
    kind: EventKind
    event: NormalizedEvent


@dataclass(frozen=True, slots=True)
class RawEventMetadata:
    payload_sha256: str
    payload_size: int
    received_at: datetime


@dataclass(frozen=True, slots=True)
class IngestResult:
    event_id: UUID
    duplicate: bool
    kind: EventKind


@dataclass(frozen=True, slots=True)
class OutboundContext:
    organization_id: UUID
    account_id: UUID
    conversation_id: UUID
    external_chat_id: int
    chat_type: str
    external_connection_id: str
    token_secret_ref: str | None
    latest_inbound_at: datetime | None
    account_active: bool
    connection_active: bool
    can_reply: bool


@dataclass(frozen=True, slots=True)
class PreparedReply:
    attempt_id: UUID
    context: OutboundContext | None
    external_message_id: int | None = None
    failure_code: str | None = None


@dataclass(frozen=True, slots=True)
class ReplyResult:
    attempt_id: UUID
    state: str
    external_message_id: int | None
    failure_code: str | None
    requires_human: bool


@dataclass(frozen=True, slots=True)
class CustomerView:
    id: UUID
    display_name: str | None
    external_user_id: int | None


@dataclass(frozen=True, slots=True)
class AssignmentView:
    user_id: UUID
    display_name: str


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    id: UUID
    customer: CustomerView | None
    mode: ConversationMode
    version: int
    assignment: AssignmentView | None
    unread: bool
    last_message_preview: str | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageView:
    id: UUID
    direction: str
    revision: int
    text: str | None
    content_type: str
    occurred_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class NoteView:
    id: UUID
    author_user_id: UUID
    body: str
    allow_in_model_context: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AiDraftView:
    id: UUID
    text: str
    state: str
    created_at: datetime
    provider: str | None
    model: str | None
    response_category: str | None
    safe_error_code: str | None
    intent_category: str
    policy_reason_codes: tuple[str, ...]
    evidence_references: tuple[dict[str, str], ...]


@dataclass(frozen=True, slots=True)
class SalesStateView:
    phase: str
    customer_has_business_intent: bool
    sales_stage: str
    intent: str | None
    requirements: dict[str, object]
    state: dict[str, object]
    version: int


@dataclass(frozen=True, slots=True)
class ConversationDetail:
    summary: ConversationSummary
    messages: tuple[MessageView, ...]
    notes: tuple[NoteView, ...]
    ai_drafts: tuple[AiDraftView, ...]
    sales_state: SalesStateView
    next_cursor: UUID | None


@dataclass(frozen=True, slots=True)
class ConversationPage:
    items: tuple[ConversationSummary, ...]
    next_cursor: UUID | None


@dataclass(frozen=True, slots=True)
class TransitionResult:
    conversation_id: UUID
    mode: ConversationMode
    version: int
    cancelled_ai_responses: int


@dataclass(frozen=True, slots=True)
class AiSendDecision:
    response_id: UUID
    allowed: bool
    failure_code: str | None
