from collections.abc import Callable
from typing import Protocol
from uuid import UUID

from ad_ops.domains.conversations.entities import (
    AiSendDecision,
    ConversationDetail,
    ConversationMode,
    ConversationPage,
    ConversationSummary,
    CustomerView,
    IngestResult,
    NormalizedUpdate,
    NoteView,
    PreparedReply,
    RawEventMetadata,
    TransitionResult,
)


class MessagingAdapter(Protocol):
    """Platform boundary. Domain/application code never accepts Telegram payload types."""

    def normalize(self, payload: bytes) -> NormalizedUpdate: ...

    async def send_text(
        self,
        *,
        token: str,
        business_connection_id: str,
        chat_id: int,
        text: str,
    ) -> int: ...


class SecretResolver(Protocol):
    def resolve(self, reference: str) -> str: ...


class ConversationUnitOfWork(Protocol):
    async def __aenter__(self) -> "ConversationUnitOfWork": ...

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None: ...

    async def commit(self) -> None: ...

    async def webhook_secret_digest(self, account_id: UUID) -> str | None: ...

    async def ingest(
        self, account_id: UUID, update: NormalizedUpdate, metadata: RawEventMetadata
    ) -> IngestResult: ...

    async def prepare_reply(
        self,
        organization_id: UUID,
        user_id: UUID,
        conversation_id: UUID,
        text: str,
        idempotency_key: str,
        request_hash: str,
        correlation_id: str,
    ) -> PreparedReply: ...

    async def mark_sent(self, attempt_id: UUID, external_message_id: int) -> None: ...

    async def mark_failed(self, attempt_id: UUID, code: str, *, ambiguous: bool) -> None: ...

    async def list_conversations(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        assignment: str,
        mode: ConversationMode | None,
        limit: int,
        cursor: UUID | None,
    ) -> ConversationPage: ...

    async def conversation_detail(
        self,
        organization_id: UUID,
        user_id: UUID,
        conversation_id: UUID,
        *,
        limit: int,
        cursor: UUID | None,
        correlation_id: str,
    ) -> ConversationDetail: ...

    async def customer(
        self,
        organization_id: UUID,
        user_id: UUID,
        customer_id: UUID,
        correlation_id: str,
    ) -> CustomerView: ...

    async def assign(
        self,
        organization_id: UUID,
        actor_user_id: UUID,
        conversation_id: UUID,
        assignee_user_id: UUID | None,
        correlation_id: str,
    ) -> ConversationSummary: ...

    async def mark_read(
        self, organization_id: UUID, user_id: UUID, conversation_id: UUID
    ) -> None: ...

    async def add_note(
        self,
        organization_id: UUID,
        user_id: UUID,
        conversation_id: UUID,
        body: str,
        allow_in_model_context: bool,
        correlation_id: str,
    ) -> NoteView: ...

    async def transition_mode(
        self,
        organization_id: UUID,
        user_id: UUID,
        conversation_id: UUID,
        target: ConversationMode,
        correlation_id: str,
        event_type: str,
        assign_to_actor: bool,
    ) -> TransitionResult: ...

    async def authorize_ai_send(self, response_id: UUID) -> AiSendDecision: ...


ConversationUnitOfWorkFactory = Callable[[], ConversationUnitOfWork]
