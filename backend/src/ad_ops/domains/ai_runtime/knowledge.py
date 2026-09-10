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
from ad_ops.infrastructure.database import SessionFactory

# A customer commonly writes a channel name without its spacing or with a small
# spelling variation (for example, "اخبارفوری" instead of "خبرفوری").  We may
# resolve that only when there is one clearly better catalog candidate.  A weak
# or tied match must never be used to disclose a plan or price.
_CHANNEL_NAME_MATCH_THRESHOLD = 0.85
_CHANNEL_NAME_MATCH_MARGIN = 0.08

# These are catalog attributes that can be answered only from the imported,
# published channel record.  They intentionally use conservative, explicit
# customer-language markers: an unrelated question must not be turned into a
# channel-profile response merely because an earlier turn mentioned a channel.
_CHANNEL_PROFILE_MARKERS: dict[str, tuple[str, ...]] = {
    "subscribers": ("ممبر", "عضو", "اعضا", "سابسکرایبر"),
    "average_views": ("بازدید", "ویو", "views"),
    "link": ("لینک", "آدرس", "شناسه", "ایدی", "آیدی", "username"),
    "category": ("دسته", "موضوع", "حوزه", "زمینه"),
}
_CHANNEL_PROFILE_OVERVIEW_MARKERS = (
    "اطلاعات کانال",
    "درباره کانال",
    "مشخصات کانال",
)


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
        self,
        organization_id: UUID,
        account_id: UUID,
        question: str,
        channel_id: UUID | None = None,
        *,
        channel_context: str | None = None,
    ) -> tuple[PublishedFact, ...]:
        """Retrieve facts for the current turn, with optional prior channel references.

        Previous customer messages may resolve a referential question such as
        "قیمتش چنده؟", but they must never make a later greeting look like a
        new request for a tariff.
        """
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
        requested_profile_fields = channel_profile_fields(query)
        wants_plan = any(
            w in query for w in ("پلن", "تعرفه", "قیمت", "هزینه", "تبلیغ", "plan", "price")
        )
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
            candidates = tuple(
                (channel.id, channel.name, channel.telegram_username) for channel in channels
            )
            if channel_id:
                channels = [c for c in channels if c.id == channel_id]
                named_channel_ids = frozenset((channel_id,))
            else:
                # Prefer a name in the current message. For a clearly catalog-related
                # follow-up ("چند ممبر دارد؟" / "تعرفه‌اش؟"), resolve only the most
                # recent unambiguous customer channel reference. This prevents an old
                # channel from leaking into a later question about a newer channel.
                named_channel_ids = resolve_channel_match(question, candidates)
                if not named_channel_ids and (wants_plan or requested_profile_fields):
                    named_channel_ids = resolve_last_channel_match(
                        channel_context or "", candidates
                    )
                if named_channel_ids:
                    channels = [channel for channel in channels if channel.id in named_channel_ids]
            ids = [c.id for c in channels]
            scored = []
            if requested_profile_fields and named_channel_ids:
                matched_channels = tuple(
                    channel for channel in channels if channel.id in named_channel_ids
                )
                if matched_channels:
                    scored.append(
                        (
                            30,
                            catalog_channel_summary_fact(
                                matched_channels, requested_profile_fields
                            ),
                        )
                    )
            elif requested_profile_fields:
                # A profile question without an explicit or safely remembered
                # channel reference must never be guessed by the model.
                scored.append((30, catalog_channel_profile_clarification_fact()))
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
            if wants_plan:
                plan_summaries: dict[UUID, list[tuple[str, str]]] = {}
                # A customer asking for a channel tariff is entitled to every
                # currently published plan. Eligibility rules must not make a
                # real published price disappear merely because campaign details
                # have not been collected yet.
                for channel in channels:
                    for plan in await uow.current(organization_id, channel.id, now):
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
                # Named channels are an unambiguous request for their published tariffs.
                # Build one response entirely from current plan records; a model must
                # not replace it with a generic greeting or omit a requested channel.
                matched_channels = tuple(
                    channel for channel in channels if channel.id in named_channel_ids
                )
                if matched_channels and all(
                    plan_summaries.get(channel.id) for channel in matched_channels
                ):
                    scored.append(
                        (
                            20,
                            catalog_plan_summaries_fact(
                                tuple(
                                    (
                                        channel.id,
                                        channel.name,
                                        tuple(plan_summaries[channel.id]),
                                    )
                                    for channel in matched_channels
                                )
                            ),
                        )
                    )
                # A generic tariff question must not disclose catalogue-wide inventory, volume,
                # or price ranges. Ask for the customer's goal and the minimum facts required to
                # return one relevant, published channel plan.
                if not any(fact.kind == "plan" for _, fact in scored):
                    scored.append((10, catalog_tariff_fact()))
            scored.sort(key=lambda item: (-item[0], item[1].id))
            return tuple(fact for _, fact in scored[:8])


def bind_published_answer(
    decision: ConversationalDecision, facts: tuple[PublishedFact, ...]
) -> tuple[ConversationalDecision, tuple[ToolEvidence, ...]]:
    selected = decision.selected_source_ids
    deterministic_catalog_fact = next(
        (
            fact
            for fact in facts
            if fact.kind in {"catalog_clarification", "catalog_summary", "catalog_channel_summary"}
        ),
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
    exact: set[UUID] = set()
    exact_aliases: dict[str, set[UUID]] = {}
    for channel_id, name, username in candidates:
        for alias in (normalize_query(name), normalize_query(username or "")):
            if alias:
                exact_aliases.setdefault(alias, set()).add(channel_id)
    for alias, channel_ids in exact_aliases.items():
        # Customer messages commonly add/remove spaces or zero-width joiners in
        # Persian channel names. Compare compact normalized forms for a true
        # alias match, while retaining the ambiguity guard for duplicate aliases.
        if alias in normalized_query or alias.replace(" ", "") in compact_query:
            # Duplicate channel names/usernames are ambiguous. A distinct set of
            # explicitly named aliases, however, is safe to return together.
            if len(channel_ids) != 1:
                return frozenset()
            exact.update(channel_ids)
    if exact:
        return frozenset(exact)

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


def resolve_last_channel_match(
    customer_context: str, candidates: tuple[tuple[UUID, str, str | None], ...]
) -> frozenset[UUID]:
    """Resolve the latest explicit channel reference in chronological customer history.

    Context is constructed from inbound messages only. Scanning message-by-message
    instead of matching the concatenated history is important: a customer may ask
    about channel A, then channel B, and then use "it" for channel B.
    """
    for message in reversed(customer_context.splitlines()):
        matched = resolve_channel_match(message, candidates)
        if matched:
            return matched
    return frozenset()


def channel_profile_fields(query: str) -> tuple[str, ...]:
    """Return the explicit imported channel attributes requested by a customer."""
    normalized = normalize_query(query)
    if any(marker in normalized for marker in _CHANNEL_PROFILE_OVERVIEW_MARKERS):
        return tuple(_CHANNEL_PROFILE_MARKERS)
    return tuple(
        field
        for field, markers in _CHANNEL_PROFILE_MARKERS.items()
        if any(marker in normalized for marker in markers)
    )


def catalog_channel_summary_fact(
    channels: tuple[ChannelRecord, ...], requested_fields: tuple[str, ...]
) -> PublishedFact:
    """Render a bounded, source-backed answer for imported channel profile fields."""
    if not channels or not requested_fields:
        raise ValueError("at least one channel and one requested profile field are required")
    labels = {
        "subscribers": "تعداد اعضا",
        "average_views": "میانگین بازدید",
        "link": "پیوند کانال",
        "category": "دسته‌بندی",
    }
    lines: list[str] = []
    source_versions: list[str] = []
    for channel in channels:
        lines.append(f"«{channel.name}»:")
        source_versions.append(f"channel:{channel.id}")
        values = {
            "subscribers": f"{channel.subscribers:,}" if channel.subscribers is not None else None,
            "average_views": (
                f"{channel.average_views:,}" if channel.average_views is not None else None
            ),
            "link": channel.public_url
            or (f"@{channel.telegram_username}" if channel.telegram_username else None),
            "category": channel.category,
        }
        for field in requested_fields:
            value = values[field]
            if value is None:
                lines.append(f"• {labels[field]}: در کاتالوگ منتشرشده ثبت نشده است.")
            else:
                lines.append(f"• {labels[field]}: {value}")
    text = "اطلاعات منتشرشده کانال:\n" + "\n".join(lines)
    if len(text) > 4096:
        raise ValueError("published channel profile exceeds the Telegram message limit")
    return PublishedFact(
        "catalog:channel-profile",
        None,
        "اطلاعات کانال",
        text,
        "catalog_channel_summary",
        tuple(source_versions),
    )


def catalog_channel_profile_clarification_fact() -> PublishedFact:
    return PublishedFact(
        "catalog:channel-profile-clarification",
        None,
        "راهنمای اطلاعات کانال",
        "حتماً. لطفاً نام یا شناسه کانال را بفرمایید تا اطلاعات منتشرشده آن را دقیق بررسی کنم.",
        "catalog_clarification",
    )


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


def catalog_plan_summaries_fact(
    channel_summaries: tuple[tuple[UUID, str, tuple[tuple[str, str], ...]], ...]
) -> PublishedFact:
    """Create one complete, bounded Telegram tariff from current plan rows."""
    if not channel_summaries:
        raise ValueError("at least one channel tariff is required")
    heading = "تعرفه‌های منتشرشده برای تبلیغ:\n"
    lines: list[str] = []
    source_versions: list[str] = []
    for _channel_id, channel_name, plan_lines in channel_summaries:
        lines.append(f"«{channel_name}»:")
        for line, source_version in plan_lines:
            lines.append(line)
            source_versions.append(source_version)
    text = heading + "\n".join(lines)
    # Telegram limits text messages to 4096 characters. Never silently drop a
    # plan or price: an oversized published tariff is rejected for human review
    # rather than sent as a misleading partial list.
    if len(text) > 4096:
        raise ValueError("published channel tariffs exceed the Telegram message limit")
    return PublishedFact(
        "catalog:plans",
        None,
        "تعرفه کانال‌ها",
        text,
        "catalog_summary",
        tuple(source_versions),
    )


def catalog_plan_summary_fact(
    channel_id: UUID, channel_name: str, plan_lines: tuple[tuple[str, str], ...]
) -> PublishedFact:
    """Backward-compatible single-channel facade for callers and previews."""
    return catalog_plan_summaries_fact(((channel_id, channel_name, plan_lines),))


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
