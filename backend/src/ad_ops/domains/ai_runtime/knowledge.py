"""Read-only published facts shared by preview and live response generation."""

from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ad_ops.domains.ai_runtime.autonomy import EvidenceKind, ToolEvidence
from ad_ops.domains.ai_runtime.context import KnowledgePassage
from ad_ops.domains.ai_runtime.decision import (
    ConversationalDecision,
    DecisionIntent,
    NextAction,
    RiskLevel,
)
from ad_ops.domains.catalog.content import normalize_query
from ad_ops.domains.catalog.content_persistence import ContentRecord, ContentVersionRecord
from ad_ops.domains.catalog.persistence import ChannelRecord, SqlAlchemyCatalogUnitOfWork
from ad_ops.domains.catalog.rules import is_eligible
from ad_ops.infrastructure.database import SessionFactory

# A customer commonly writes a channel name without its spacing or with a small
# spelling variation (for example, "اخبارفوری" instead of "خبرفوری").  We may
# resolve that only when there is one clearly better catalog candidate.  A weak
# or tied match must never be used to disclose a plan or price.
_CHANNEL_NAME_MATCH_THRESHOLD = 0.85
_CHANNEL_NAME_MATCH_MARGIN = 0.08


@dataclass(frozen=True)
class PublishedFact:
    id: str
    channel_id: UUID | None
    title: str
    text: str
    kind: str
    source_versions: tuple[str, ...] = ()

    def passage(self) -> KnowledgePassage:
        return KnowledgePassage(passage_id=self.id, policy_version=self.id, content=self.text)

    def evidence(self) -> ToolEvidence:
        plan = self.kind in {"plan", "catalog_summary"}
        return ToolEvidence(
            kind=EvidenceKind.ELIGIBLE_PLANS if plan else EvidenceKind.APPROVED_FAQ,
            source_tool="get_eligible_plans" if plan else "lookup_approved_knowledge",
            source_version=self.id,
            source_versions=self.source_versions or (self.id,),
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
                candidates = tuple(
                    (channel.id, channel.name, channel.telegram_username) for channel in channels
                )
                named_channel_ids = resolve_channel_match(query, candidates)
                if named_channel_ids:
                    channels = [channel for channel in channels if channel.id in named_channel_ids]
            channel_candidates = tuple(
                (channel.id, channel.name, channel.telegram_username) for channel in channels
            )
            named_channel_ids = resolve_channel_match(query, channel_candidates)
            ids = [c.id for c in channels]
            scored = []
            for channel in channels:
                searchable = normalize_query(
                    " ".join(
                        x
                        for x in (
                            channel.name,
                            channel.telegram_username or "",
                            channel.category or "",
                        )
                        if x
                    )
                )
                score = len(words & set(searchable.split()))
                if score == 0:
                    continue
                parts = [channel.name]
                if channel.telegram_username:
                    parts.append(f"شناسه: @{channel.telegram_username}")
                if channel.category:
                    parts.append(f"دسته‌بندی: {channel.category}")
                if channel.subscribers is not None:
                    parts.append(f"تعداد اعضا: {channel.subscribers:,}")
                if channel.average_views is not None:
                    parts.append(f"میانگین بازدید: {channel.average_views:,}")
                if channel.public_url:
                    parts.append(channel.public_url)
                scored.append(
                    (
                        score,
                        PublishedFact(
                            f"channel:{channel.id}",
                            channel.id,
                            channel.name,
                            "\n".join(parts),
                            "channel",
                        ),
                    )
                )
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
                            "تعداد اعضای اعلام‌شده توسط مدیر: "
                            f"{data['subscribers']}؛ تاریخ مشاهده: {data['observed_at']}"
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
                plan_summaries: dict[UUID, list[tuple[str, str]]] = {}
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
                        answer = "\n".join(
                            (
                                channel.name + " — " + plan.data.name,
                                plan.data.description or "",
                                f"قیمت: {price}",
                                constraints,
                            )
                        ).strip()
                        placement_score = len(words & set(normalize_query(plan.data.name).split()))
                        channel_named = channel.id in named_channel_ids
                        if not (placement_score or channel_named):
                            continue
                        if channel_named:
                            plan_summaries.setdefault(channel.id, []).append(
                                (f"• {plan.data.name}: {price}", f"plan:{plan.id}")
                            )
                        scored.append(
                            (
                                5 + placement_score,
                                PublishedFact(
                                    f"plan:{plan.id}",
                                    channel.id,
                                    plan.data.name,
                                    answer[:3500],
                                    "plan",
                                ),
                            )
                        )
                # A named channel is an unambiguous request for its published tariff.
                # Build that reply entirely from current plan records; a model must not
                # be allowed to replace these facts with a generic greeting.
                matched_channel = next(
                    (channel for channel in channels if channel.id in named_channel_ids),
                    None,
                )
                if matched_channel and plan_summaries.get(matched_channel.id):
                    scored.append(
                        (
                            20,
                            catalog_plan_summary_fact(
                                matched_channel.id,
                                matched_channel.name,
                                tuple(plan_summaries[matched_channel.id]),
                            ),
                        )
                    )
                # A generic tariff question must not disclose catalogue-wide inventory, volume,
                # or price ranges. Ask for the customer's goal and the minimum facts required to
                # return one relevant, published channel plan.
                if not any(fact.kind == "plan" for _, fact in scored):
                    scored.append(
                        (10, catalog_tariff_fact(matched_channel.name if matched_channel else None))
                    )
            scored.sort(key=lambda item: (-item[0], item[1].id))
            return tuple(fact for _, fact in scored[:8])


def bind_published_answer(
    decision: ConversationalDecision, facts: tuple[PublishedFact, ...]
) -> tuple[ConversationalDecision, tuple[ToolEvidence, ...]]:
    selected = decision.selected_source_ids
    deterministic_catalog_fact = next(
        (fact for fact in facts if fact.kind in {"catalog_clarification", "catalog_summary"}),
        None,
    )
    # This response is application-authored from the published catalog. It remains safe when a
    # provider cannot select a passage, rather than producing an unhelpful fallback.
    if deterministic_catalog_fact is not None and not selected:
        return _bind_fact(decision, deterministic_catalog_fact)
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
    return _bind_fact(decision, chosen[0])


def _bind_fact(
    decision: ConversationalDecision, fact: PublishedFact
) -> tuple[ConversationalDecision, tuple[ToolEvidence, ...]]:
    updated = decision.model_copy(
        update={
            # This text and its evidence originate in the application-owned,
            # published catalogue, not in untrusted model output.  A fail-closed
            # model result must not lower confidence in this independently verified
            # answer and strand a customer turn in draft-only state.
            "confidence": 1.0,
            "intent": DecisionIntent.PLAN_EXPLANATION
            if fact.kind in {"plan", "catalog_summary"}
            else DecisionIntent.ORDINARY_QUESTION,
            "next_action": NextAction.ANSWER,
            "requested_tool": None,
            "requires_human": False,
            "risk_level": RiskLevel.LOW,
            "customer_message": fact.text,
        }
    )
    return updated, (fact.evidence(),)


def resolve_channel_match(
    query: str, candidates: tuple[tuple[UUID, str, str | None], ...]
) -> frozenset[UUID]:
    """Return one unambiguous exact or near-exact channel-name match.

    This deliberately operates only on short token windows, rather than comparing
    an entire customer sentence to a channel name.  It also returns no result when
    multiple channels are similarly close.
    """
    normalized_query = normalize_query(query)
    if not normalized_query:
        return frozenset()
    compact_query = normalized_query.replace(" ", "")
    exact = {
        channel_id
        for channel_id, name, username in candidates
        if normalize_query(name) in normalized_query
        or bool(username and normalize_query(username) in normalized_query)
    }
    if exact:
        return frozenset(exact) if len(exact) == 1 else frozenset()

    scored: list[tuple[float, UUID]] = []
    for channel_id, name, username in candidates:
        aliases = (normalize_query(name).replace(" ", ""), normalize_query(username or ""))
        score = max(
            (
                SequenceMatcher(None, alias, compact_query).ratio()
                for alias in aliases
                if len(alias) >= 4
            ),
            default=0.0,
        )
        # Whole-sentence similarity is intentionally insufficient.  Score every
        # compact token too, which handles the usual one-word channel reference.
        for token in normalized_query.split():
            score = max(
                score,
                *(
                    SequenceMatcher(None, alias, token).ratio()
                    for alias in aliases
                    if len(alias) >= 4
                ),
            )
        if score >= _CHANNEL_NAME_MATCH_THRESHOLD:
            scored.append((score, channel_id))
    scored.sort(reverse=True)
    if not scored or (
        len(scored) > 1 and scored[0][0] - scored[1][0] < _CHANNEL_NAME_MATCH_MARGIN
    ):
        return frozenset()
    return frozenset((scored[0][1],))


def catalog_tariff_fact(channel_name: str | None = None) -> PublishedFact:
    message = (
        "حتماً. برای اینکه گزینه مناسب را معرفی کنم، لطفاً بفرمایید هدف تبلیغ‌تان چیست "
        "و نام کانال یا نوع جایگاه مدنظرتان را هم بفرستید."
    )
    if channel_name:
        message = (
            f"برای تبلیغ در کانال «{channel_name}»، لطفاً هدف تبلیغ و نوع جایگاه مدنظرتان "
            "را بفرمایید تا گزینه‌های منتشرشده را دقیق بررسی کنم."
        )
    return PublishedFact(
        "catalog:tariff-clarification",
        None,
        "راهنمای تعرفه",
        message,
        "catalog_clarification",
    )


def catalog_plan_summary_fact(
    channel_id: UUID, channel_name: str, plan_lines: tuple[tuple[str, str], ...]
) -> PublishedFact:
    """Create a bounded, application-authored tariff response from live plan rows."""
    prefix = f"تعرفه‌های منتشرشده برای تبلیغ در کانال «{channel_name}»:\n"
    lines: list[str] = []
    length = len(prefix)
    source_versions: list[str] = []
    for line, source_version in plan_lines:
        # Never split a price line. This keeps every displayed amount attributable
        # to one complete published placement.
        if len(source_versions) == 8 or length + len(line) + 1 > 3600:
            break
        lines.append(line)
        source_versions.append(source_version)
        length += len(line) + 1
    if len(lines) < len(plan_lines):
        lines.append("برای بررسی سایر جایگاه‌های منتشرشده، لطفاً نوع جایگاه مدنظرتان را بفرمایید.")
    return PublishedFact(
        f"channel:{channel_id}",
        channel_id,
        f"تعرفه {channel_name}",
        prefix + "\n".join(lines),
        "catalog_summary",
        tuple(source_versions),
    )


async def source_versions_current(
    session: AsyncSession,
    organization_id: UUID,
    account_id: UUID,
    references: list[dict[str, Any]],
    now: datetime,
) -> bool:
    """Dispatch-time validation, under the response/conversation authorization lock."""
    from sqlalchemy import exists, or_

    from ad_ops.domains.catalog.content_persistence import PlanSupersessionRecord
    from ad_ops.domains.catalog.persistence import AdvertisingPlanRecord, PlanVersionRecord

    for reference in references:
        source = reference.get("source_version", "")
        if not source.startswith(("content:", "plan:", "channel:")):
            continue  # Existing evidence kinds have their own domain authorization.
        try:
            identifier = UUID(source.split(":", 1)[1])
        except ValueError:
            return False
        if source.startswith("content:"):
            pair = (
                await session.execute(
                    select(ContentRecord, ContentVersionRecord)
                    .join(ContentVersionRecord, ContentVersionRecord.content_id == ContentRecord.id)
                    .where(
                        ContentVersionRecord.id == identifier,
                        ContentRecord.organization_id == organization_id,
                        ContentVersionRecord.organization_id == organization_id,
                        ContentRecord.archived_at.is_(None),
                        ContentVersionRecord.state == "PUBLISHED",
                        ContentVersionRecord.withdrawn_at.is_(None),
                    )
                )
            ).one_or_none()
            if pair is None:
                return False
            if pair[0].channel_id is not None and not await session.scalar(
                select(ChannelRecord.id).where(
                    ChannelRecord.id == pair[0].channel_id,
                    ChannelRecord.organization_id == organization_id,
                    ChannelRecord.account_id == account_id,
                    ChannelRecord.state == "ACTIVE",
                )
            ):
                return False
        elif source.startswith("plan:"):
            found = await session.scalar(
                select(PlanVersionRecord.id)
                .join(AdvertisingPlanRecord, AdvertisingPlanRecord.id == PlanVersionRecord.plan_id)
                .join(ChannelRecord, ChannelRecord.id == AdvertisingPlanRecord.channel_id)
                .where(
                    PlanVersionRecord.id == identifier,
                    PlanVersionRecord.organization_id == organization_id,
                    ChannelRecord.organization_id == organization_id,
                    ChannelRecord.account_id == account_id,
                    ChannelRecord.state == "ACTIVE",
                    AdvertisingPlanRecord.state == "ACTIVE",
                    PlanVersionRecord.state == "PUBLISHED",
                    PlanVersionRecord.valid_from <= now,
                    or_(PlanVersionRecord.valid_to.is_(None), PlanVersionRecord.valid_to > now),
                    ~exists().where(
                        PlanSupersessionRecord.version_id == identifier,
                        PlanSupersessionRecord.effective_at <= now,
                    ),
                )
            )
            if found is None:
                return False
        else:
            found = await session.scalar(
                select(ChannelRecord.id).where(
                    ChannelRecord.id == identifier,
                    ChannelRecord.organization_id == organization_id,
                    ChannelRecord.account_id == account_id,
                    ChannelRecord.state == "ACTIVE",
                )
            )
            if found is None:
                return False
    return True
