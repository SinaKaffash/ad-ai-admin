"""Read-only published facts shared by preview and live response generation."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID
from sqlalchemy import select
from ad_ops.domains.catalog.content import normalize_query
from ad_ops.domains.catalog.content_persistence import ContentRecord, ContentVersionRecord
from ad_ops.domains.catalog.persistence import ChannelRecord, SqlAlchemyCatalogUnitOfWork
from ad_ops.domains.catalog.rules import is_eligible
from ad_ops.domains.ai_runtime.autonomy import ToolEvidence, EvidenceKind
from ad_ops.domains.ai_runtime.context import KnowledgePassage
from ad_ops.domains.ai_runtime.decision import ConversationalDecision, DecisionIntent, NextAction
from ad_ops.infrastructure.database import SessionFactory


@dataclass(frozen=True)
class PublishedFact:
    id: str
    channel_id: UUID | None
    title: str
    text: str
    kind: str

    def passage(self) -> KnowledgePassage:
        return KnowledgePassage(passage_id=self.id, policy_version=self.id, content=self.text)

    def evidence(self) -> ToolEvidence:
        plan = self.kind == "plan"
        return ToolEvidence(
            kind=EvidenceKind.ELIGIBLE_PLANS if plan else EvidenceKind.APPROVED_FAQ,
            source_tool="get_eligible_plans" if plan else "lookup_approved_knowledge",
            source_version=self.id,
            customer_safe_text=self.text,
        )


class PublishedKnowledgeReader:
    def __init__(self, sessions: SessionFactory):
        self.sessions = sessions

    async def retrieve(
        self, organization_id: UUID, account_id: UUID, question: str, channel_id: UUID | None = None
    ) -> tuple[PublishedFact, ...]:
        query = normalize_query(question)
        words = set(query.split()) - {
            "من",
            "شما",
            "از",
            "به",
            "در",
            "را",
            "و",
            "است",
            "چیست",
            "چیه",
            "برای",
        }
        now = datetime.now(UTC)
        async with SqlAlchemyCatalogUnitOfWork(self.sessions) as uow:
            channels = list(
                await uow.session.scalars(
                    select(ChannelRecord)
                    .where(
                        ChannelRecord.organization_id == organization_id,
                        ChannelRecord.account_id == account_id,
                        ChannelRecord.state == "ACTIVE",
                    )
                    .order_by(ChannelRecord.id)
                    .limit(100)
                )
            )
            if channel_id:
                channels = [c for c in channels if c.id == channel_id]
            else:
                named = [c for c in channels if normalize_query(c.name) in query]
                if named:
                    channels = named
            ids = [c.id for c in channels]
            rows = (
                await uow.session.execute(
                    select(ContentRecord, ContentVersionRecord)
                    .join(ContentVersionRecord, ContentVersionRecord.content_id == ContentRecord.id)
                    .where(
                        ContentRecord.organization_id == organization_id,
                        ContentVersionRecord.organization_id == organization_id,
                        ContentRecord.archived_at.is_(None),
                        ContentVersionRecord.state == "PUBLISHED",
                        ContentVersionRecord.withdrawn_at.is_(None),
                        (ContentRecord.channel_id.is_(None)) | ContentRecord.channel_id.in_(ids),
                    )
                    .order_by(ContentRecord.id)
                    .limit(200)
                )
            ).all()
            scored = []
            for content, version in rows:
                data = version.payload
                searchable = normalize_query(" ".join([data["title"], *data.get("questions", [])]))
                score = len(words & set(searchable.split()))
                if score == 0:
                    continue
                answer = data.get("answer", "")
                if content.kind == "PROFILE":
                    parts = [
                        data["title"],
                        answer,
                        data.get("public_url", ""),
                        data.get("subject", ""),
                        data.get("audience", ""),
                    ]
                    if data.get("subscribers") is not None:
                        parts.append(
                            f"تعداد اعضای اعلام‌شده توسط مدیر: {data['subscribers']}؛ تاریخ مشاهده: {data['observed_at']}"
                        )
                    answer = "\n".join(p for p in parts if p)
                if answer:
                    scored.append(
                        (
                            score,
                            PublishedFact(
                                f"content:{version.id}",
                                content.channel_id,
                                data["title"],
                                answer[:3500],
                                "knowledge",
                            ),
                        )
                    )
            wants_plan = any(
                w in query for w in ("پلن", "تعرفه", "قیمت", "هزینه", "تبلیغ", "plan", "price")
            )
            if wants_plan:
                # No guessed eligibility: only unrestricted plans pass empty criteria.
                for channel in channels:
                    for plan in await uow.current(organization_id, channel.id, now):
                        if not is_eligible(plan.data.eligibility_rules, {}):
                            continue
                        amount = plan.data.price_minor_units
                        price = (
                            f"{amount // 10:,} تومان"
                            if plan.data.currency == "IRR" and amount % 10 == 0
                            else f"{amount:,} {plan.data.currency}"
                        )
                        constraints = "؛ ".join(
                            f"{c.key}: {c.value} {c.unit or ''}"
                            for c in plan.data.content_constraints
                        )
                        answer = f"{channel.name} — {plan.data.name}\n{plan.data.description or ''}\nقیمت: {price}\n{constraints}".strip()
                        scored.append(
                            (
                                3,
                                PublishedFact(
                                    f"plan:{plan.id}",
                                    channel.id,
                                    plan.data.name,
                                    answer[:3500],
                                    "plan",
                                ),
                            )
                        )
            scored.sort(key=lambda item: (-item[0], item[1].id))
            return tuple(fact for _, fact in scored[:8])


def bind_published_answer(decision: ConversationalDecision, facts: tuple[PublishedFact, ...]):
    selected = decision.selected_source_ids
    if not selected or decision.requires_human or decision.risk_level.value != "low":
        return decision, ()
    mapping = {f.id: f for f in facts}
    if len(set(selected)) != len(selected) or any(x not in mapping for x in selected):
        from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION

        return FAIL_CLOSED_DECISION, ()
    chosen = [mapping[x] for x in selected]
    if len(chosen) != 1:
        from ad_ops.domains.ai_runtime.decision import FAIL_CLOSED_DECISION

        return FAIL_CLOSED_DECISION, ()
    fact = chosen[0]
    updated = decision.model_copy(
        update={
            "intent": DecisionIntent.PLAN_EXPLANATION
            if fact.kind == "plan"
            else DecisionIntent.ORDINARY_QUESTION,
            "next_action": NextAction.ANSWER,
            "requested_tool": None,
            "customer_message": fact.text,
        }
    )
    return updated, (fact.evidence(),)

async def source_versions_current(session, organization_id, account_id, references, now):
    """Dispatch-time validation, under the response/conversation authorization lock."""
    from ad_ops.domains.catalog.persistence import PlanVersionRecord, AdvertisingPlanRecord
    from ad_ops.domains.catalog.content_persistence import PlanSupersessionRecord
    from sqlalchemy import exists, or_
    for reference in references:
        source = reference.get("source_version", "")
        if not source.startswith(("content:", "plan:")):
            continue  # Existing evidence kinds have their own domain authorization.
        try:
            identifier = UUID(source.split(":", 1)[1])
        except ValueError:
            return False
        if source.startswith("content:"):
            pair = (await session.execute(select(ContentRecord, ContentVersionRecord).join(ContentVersionRecord,
                ContentVersionRecord.content_id == ContentRecord.id).where(
                ContentVersionRecord.id == identifier, ContentRecord.organization_id == organization_id,
                ContentVersionRecord.organization_id == organization_id, ContentRecord.archived_at.is_(None),
                ContentVersionRecord.state == "PUBLISHED", ContentVersionRecord.withdrawn_at.is_(None)))).one_or_none()
            if pair is None:
                return False
            if pair[0].channel_id is not None and not await session.scalar(select(ChannelRecord.id).where(
                ChannelRecord.id == pair[0].channel_id, ChannelRecord.organization_id == organization_id,
                ChannelRecord.account_id == account_id, ChannelRecord.state == "ACTIVE")):
                return False
        else:
            found = await session.scalar(select(PlanVersionRecord.id).join(AdvertisingPlanRecord,
                AdvertisingPlanRecord.id == PlanVersionRecord.plan_id).join(ChannelRecord,
                ChannelRecord.id == AdvertisingPlanRecord.channel_id).where(
                PlanVersionRecord.id == identifier, PlanVersionRecord.organization_id == organization_id,
                ChannelRecord.organization_id == organization_id, ChannelRecord.account_id == account_id,
                ChannelRecord.state == "ACTIVE", AdvertisingPlanRecord.state == "ACTIVE",
                PlanVersionRecord.state == "PUBLISHED", PlanVersionRecord.valid_from <= now,
                or_(PlanVersionRecord.valid_to.is_(None), PlanVersionRecord.valid_to > now),
                ~exists().where(PlanSupersessionRecord.version_id == identifier, PlanSupersessionRecord.effective_at <= now)))
            if found is None:
                return False
    return True
