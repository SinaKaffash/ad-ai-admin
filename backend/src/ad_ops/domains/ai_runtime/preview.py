"""Read-only preview through the same provider, published retrieval and send policy."""

import json
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from ad_ops.domains.ai_runtime.autonomy import (
    AutonomyCandidate,
    AutonomyPolicyGate,
    AutonomyReviewContext,
)
from ad_ops.domains.ai_runtime.context import PromptSection
from ad_ops.domains.ai_runtime.decision import CONVERSATIONAL_INSTRUCTIONS, ConversationalDecision
from ad_ops.domains.ai_runtime.knowledge import PublishedKnowledgeReader, bind_published_answer
from ad_ops.domains.ai_runtime.persistence import SqlAlchemyPromptRegistry
from ad_ops.domains.ai_runtime.provider import ProviderCompletion, ProviderConfig, ProviderRequest
from ad_ops.domains.catalog.workspace_persistence import WorkspaceRepository
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.identity.permissions import Permission
from ad_ops.shared.errors import ApplicationError


class PreviewInput(BaseModel):
    account_id: UUID
    channel_id: UUID | None = None
    question: str = Field(min_length=1, max_length=2000)


async def preview_answer(sessions, provider, config: ProviderConfig, principal, body: PreviewInput):
    async with WorkspaceRepository(sessions) as repo:
        await repo.require(principal, Permission.CATALOG_READ, body.channel_id)
        accounts = await repo.accounts(principal, limit=100)
        if str(body.account_id) not in {a["id"] for a in accounts["items"]}:
            raise ApplicationError("ACCOUNT_NOT_FOUND", "حساب پیدا نشد.", 404)
        if body.channel_id:
            channel = await repo.channel(principal, body.channel_id)
            if channel["account_id"] != str(body.account_id):
                raise ApplicationError("CHANNEL_NOT_FOUND", "کانال پیدا نشد.", 404)
    facts = await PublishedKnowledgeReader(sessions).retrieve(
        principal.organization_id, body.account_id, body.question, body.channel_id
    )
    prompt = await SqlAlchemyPromptRegistry(sessions).active(
        principal.organization_id, "conversation.decision"
    )
    request = ProviderRequest(
        prompt_version=str(prompt.version),
        config=config,
        instructions=prompt.instructions
        + "\n"
        + CONVERSATIONAL_INSTRUCTIONS
        + (
            "\nSelect exactly one matching passage_id in selected_source_ids when a supplied "
            "source answers the question. Select only supplied IDs; use [] when no answer or "
            "the channel is ambiguous. Phrase a selected source naturally without adding facts."
        ),
        sections=(
            PromptSection(
                name="customer_message_batch",
                content_json=json.dumps([body.question], ensure_ascii=False),
            ),
            PromptSection(
                name="approved_knowledge",
                content_json=json.dumps(
                    [f.passage().model_dump(mode="json") for f in facts], ensure_ascii=False
                ),
            ),
        ),
        output_json_schema=ConversationalDecision.model_json_schema(),
        completion_validator=_validate_preview_completion,
    )
    try:
        completion = await provider.complete(request)
        original = ConversationalDecision.model_validate_json(completion.output_json)
    except Exception as exc:
        raise ApplicationError(
            "AI_PREVIEW_UNAVAILABLE", "پیش‌نمایش هوش مصنوعی آماده نشد؛ دوباره تلاش کنید.", 503
        ) from exc
    decision, evidence = bind_published_answer(original, facts)
    cid = uuid4()
    result = AutonomyPolicyGate().evaluate(
        AutonomyCandidate(
            response_id=uuid4(),
            organization_id=principal.organization_id,
            conversation_id=cid,
            conversation_version=1,
            decision_run_id=uuid4(),
            decision=decision,
            evidence=evidence,
        ),
        AutonomyReviewContext(
            organization_id=principal.organization_id,
            account_id=body.account_id,
            conversation_id=cid,
            customer_id=uuid4(),
            conversation_version=1,
            conversation_mode=ConversationMode.AI_ACTIVE,
            organization_enabled=True,
            account_enabled=True,
            rollout_percentage=100,
            customer_allowlisted=False,
        ),
    )
    async with WorkspaceRepository(sessions) as repo:
        repo.audit(
            principal,
            "AI_PREVIEW_COMPLETED",
            principal.organization_id,
            {"allowed": result.allowed, "sources": [e.source_version for e in evidence]},
        )
        await repo.commit()
    return {
        "answer": decision.customer_message,
        "allowed": result.allowed,
        "reasons": result.reason_codes,
        "sources": [
            {"id": f.id, "title": f.title} for f in facts if f.id in decision.selected_source_ids
        ],
        "notice": "این پیش‌نمایش فقط بررسی محتوایی است؛ کنترل‌های ارسال زنده جداگانه اعمال می‌شوند.",
    }


def _validate_preview_completion(completion: ProviderCompletion) -> None:
    """Make malformed structured output eligible for provider failover."""

    ConversationalDecision.model_validate_json(completion.output_json)
