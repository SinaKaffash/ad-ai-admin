import hashlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from ad_ops.domains.conversations.entities import (
    ConversationDetail,
    ConversationMode,
    ConversationPage,
    ConversationSummary,
    CustomerView,
    IngestResult,
    NoteView,
    OutboundContext,
    RawEventMetadata,
    ReplyResult,
    TransitionResult,
)
from ad_ops.domains.conversations.ports import (
    ConversationUnitOfWorkFactory,
    MessagingAdapter,
    SecretResolver,
)
from ad_ops.domains.identity.entities import Principal
from ad_ops.domains.identity.security import HmacTokenProtector
from ad_ops.shared.errors import ApplicationError

Clock = Callable[[], datetime]
logger = logging.getLogger(__name__)


_MODE_TRANSITIONS: dict[ConversationMode, frozenset[ConversationMode]] = {
    ConversationMode.AI_ACTIVE: frozenset(ConversationMode),
    ConversationMode.AI_DRAFT_ONLY: frozenset(ConversationMode),
    ConversationMode.HUMAN_ACTIVE: frozenset(ConversationMode),
    ConversationMode.PAUSED: frozenset(ConversationMode),
    ConversationMode.CLOSED: frozenset({ConversationMode.HUMAN_ACTIVE}),
}


def validate_mode_transition(current: ConversationMode, target: ConversationMode) -> None:
    if current == target:
        return
    if target not in _MODE_TRANSITIONS[current]:
        raise ApplicationError(
            "CONVERSATION_MODE_TRANSITION_INVALID",
            "The requested conversation mode transition is not allowed.",
            409,
        )


class InboxService:
    def __init__(self, uow_factory: ConversationUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def list(
        self,
        principal: Principal,
        *,
        assignment: str,
        mode: ConversationMode | None,
        limit: int,
        cursor: UUID | None,
    ) -> ConversationPage:
        async with self._uow_factory() as uow:
            result = await uow.list_conversations(
                principal.organization_id,
                principal.user_id,
                assignment=assignment,
                mode=mode,
                limit=limit,
                cursor=cursor,
            )
            await uow.commit()
            return result

    async def detail(
        self,
        principal: Principal,
        conversation_id: UUID,
        *,
        limit: int,
        cursor: UUID | None,
        correlation_id: str,
    ) -> ConversationDetail:
        async with self._uow_factory() as uow:
            result = await uow.conversation_detail(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                limit=limit,
                cursor=cursor,
                correlation_id=correlation_id,
            )
            await uow.commit()
            return result

    async def customer(
        self, principal: Principal, customer_id: UUID, correlation_id: str
    ) -> CustomerView:
        async with self._uow_factory() as uow:
            result = await uow.customer(
                principal.organization_id, principal.user_id, customer_id, correlation_id
            )
            await uow.commit()
            return result

    async def assign(
        self,
        principal: Principal,
        conversation_id: UUID,
        assignee_user_id: UUID | None,
        correlation_id: str,
    ) -> ConversationSummary:
        async with self._uow_factory() as uow:
            result = await uow.assign(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                assignee_user_id,
                correlation_id,
            )
            await uow.commit()
            return result

    async def mark_read(self, principal: Principal, conversation_id: UUID) -> None:
        async with self._uow_factory() as uow:
            await uow.mark_read(principal.organization_id, principal.user_id, conversation_id)
            await uow.commit()

    async def add_note(
        self,
        principal: Principal,
        conversation_id: UUID,
        body: str,
        allow_in_model_context: bool,
        correlation_id: str,
    ) -> NoteView:
        normalized = body.strip()
        if not normalized or len(normalized) > 4000:
            raise ApplicationError("INVALID_INTERNAL_NOTE", "The note is invalid.", 422)
        async with self._uow_factory() as uow:
            result = await uow.add_note(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                normalized,
                allow_in_model_context,
                correlation_id,
            )
            await uow.commit()
            return result

    async def transition(
        self,
        principal: Principal,
        conversation_id: UUID,
        target: ConversationMode,
        correlation_id: str,
    ) -> TransitionResult:
        async with self._uow_factory() as uow:
            result = await uow.transition_mode(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                target,
                correlation_id,
                "CONVERSATION_MODE_CHANGED",
                False,
            )
            await uow.commit()
            return result

    async def takeover(
        self, principal: Principal, conversation_id: UUID, correlation_id: str
    ) -> TransitionResult:
        async with self._uow_factory() as uow:
            result = await uow.transition_mode(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                ConversationMode.HUMAN_ACTIVE,
                correlation_id,
                "CONVERSATION_TAKEN_OVER",
                True,
            )
            await uow.commit()
            return result

    async def release(
        self,
        principal: Principal,
        conversation_id: UUID,
        target: ConversationMode,
        correlation_id: str,
    ) -> TransitionResult:
        if target not in {ConversationMode.AI_ACTIVE, ConversationMode.AI_DRAFT_ONLY}:
            raise ApplicationError(
                "CONVERSATION_RELEASE_TARGET_INVALID",
                "Release must return the conversation to an AI mode.",
                422,
            )
        async with self._uow_factory() as uow:
            result = await uow.transition_mode(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                target,
                correlation_id,
                "CONVERSATION_RELEASED",
                False,
            )
            await uow.commit()
            return result


class WebhookService:
    def __init__(
        self,
        uow_factory: ConversationUnitOfWorkFactory,
        adapter: MessagingAdapter,
        secret_protector: HmacTokenProtector,
        *,
        max_payload_bytes: int,
        clock: Clock | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._adapter = adapter
        self._secrets = secret_protector
        self._max_payload_bytes = max_payload_bytes
        self._clock = clock or (lambda: datetime.now(UTC))

    async def receive(
        self, account_id: UUID, supplied_secret: str | None, body: bytes
    ) -> IngestResult:
        # Authenticate before parsing so an attacker cannot use validation as an oracle.
        async with self._uow_factory() as uow:
            digest = await uow.webhook_secret_digest(account_id)
        if (
            digest is None
            or supplied_secret is None
            or not self._secrets.equals_digest(supplied_secret, digest)
        ):
            raise ApplicationError(
                "TELEGRAM_WEBHOOK_UNAUTHORIZED", "The webhook request is unauthorized.", 401
            )
        if len(body) > self._max_payload_bytes:
            raise ApplicationError(
                "TELEGRAM_WEBHOOK_TOO_LARGE", "The webhook payload is too large.", 413
            )
        update = self._adapter.normalize(body)
        metadata = RawEventMetadata(hashlib.sha256(body).hexdigest(), len(body), self._clock())
        async with self._uow_factory() as uow:
            result = await uow.ingest(account_id, update, metadata)
            await uow.commit()
        logger.info(
            "Telegram webhook event ingested",
            extra={
                "fields": {
                    "account_id": str(account_id),
                    "event_id": str(result.event_id),
                    "event_type": result.kind.value,
                    "duplicate": result.duplicate,
                }
            },
        )
        return result


class ReplyService:
    def __init__(
        self,
        uow_factory: ConversationUnitOfWorkFactory,
        adapter: MessagingAdapter,
        secret_resolver: SecretResolver,
    ) -> None:
        self._uow_factory = uow_factory
        self._adapter = adapter
        self._secret_resolver = secret_resolver

    async def send_text(
        self,
        principal: Principal,
        conversation_id: UUID,
        text: str,
        idempotency_key: str,
        correlation_id: str,
    ) -> ReplyResult:
        normalized_text = text.strip()
        if not normalized_text or len(normalized_text) > 4096:
            raise ApplicationError(
                "INVALID_REPLY_TEXT", "Reply text must contain between 1 and 4096 characters.", 422
            )
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ApplicationError(
                "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key is required.", 422
            )
        request_hash = hashlib.sha256(f"{conversation_id}:{normalized_text}".encode()).hexdigest()
        async with self._uow_factory() as uow:
            prepared = await uow.prepare_reply(
                principal.organization_id,
                principal.user_id,
                conversation_id,
                normalized_text,
                key,
                request_hash,
                correlation_id,
            )
            await uow.commit()
        if prepared.external_message_id is not None:
            return ReplyResult(
                prepared.attempt_id, "SENT", prepared.external_message_id, None, False
            )
        if prepared.failure_code is not None:
            return ReplyResult(prepared.attempt_id, "ESCALATED", None, prepared.failure_code, True)
        assert prepared.context is not None
        assert prepared.context.token_secret_ref is not None
        try:
            token = self._secret_resolver.resolve(prepared.context.token_secret_ref)
            external_id = await self._adapter.send_text(
                token=token,
                business_connection_id=prepared.context.external_connection_id,
                chat_id=prepared.context.external_chat_id,
                text=normalized_text,
            )
        except ApplicationError as exc:
            ambiguous = exc.code == "TELEGRAM_SEND_OUTCOME_UNKNOWN"
            async with self._uow_factory() as uow:
                await uow.mark_failed(prepared.attempt_id, exc.code, ambiguous=ambiguous)
                await uow.commit()
            raise
        async with self._uow_factory() as uow:
            await uow.mark_sent(prepared.attempt_id, external_id)
            await uow.commit()
        return ReplyResult(prepared.attempt_id, "SENT", external_id, None, False)


def reply_window_open(latest_inbound_at: datetime | None, now: datetime) -> bool:
    if latest_inbound_at is None:
        return False
    return latest_inbound_at >= now - timedelta(hours=24)


def reply_eligibility_failure(context: OutboundContext, now: datetime) -> str | None:
    if not context.account_active:
        return "MESSAGING_ACCOUNT_DISABLED"
    if not context.connection_active:
        return "TELEGRAM_CONNECTION_REVOKED"
    if not context.can_reply:
        return "TELEGRAM_REPLY_NOT_ALLOWED"
    if context.chat_type != "private" or not reply_window_open(context.latest_inbound_at, now):
        return "TELEGRAM_REPLY_WINDOW_CLOSED"
    if not context.token_secret_ref:
        return "TELEGRAM_CREDENTIAL_NOT_CONFIGURED"
    return None
