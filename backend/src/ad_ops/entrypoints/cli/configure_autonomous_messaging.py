"""Explicitly configure a development organization's Telegram autonomous-reply rollout."""

import argparse
import asyncio
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.conversations.persistence import (
    ConversationAssignmentRecord,
    ConversationRecord,
)
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings


async def configure(
    organization_slug: str,
    rollout_percentage: int,
    *,
    release_human_active: bool = False,
) -> tuple[int, int, int]:
    """Enable a local rollout and, when explicitly requested, release human-held threads.

    Releasing a conversation from human control is intentionally opt-in.  This
    command is development-only and records the bulk action so a local pilot
    can be enabled without bypassing the normal inbox transition safeguards.
    """

    if not 1 <= rollout_percentage <= 100:
        raise ValueError("rollout percentage must be between 1 and 100")
    settings = get_settings()
    if settings.environment != "development":
        raise ValueError("This local rollout command is available only in development")
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            organization = await session.scalar(
                select(OrganizationRecord)
                .where(OrganizationRecord.slug == organization_slug)
                .with_for_update()
            )
            if organization is None:
                raise ValueError("organization was not found")
            accounts = list(
                await session.scalars(
                    select(MessagingAccountRecord)
                    .where(
                        MessagingAccountRecord.organization_id == organization.id,
                        MessagingAccountRecord.state == "ACTIVE",
                    )
                    .with_for_update()
                )
            )
            if not accounts:
                raise ValueError("organization has no active messaging accounts")
            organization.autonomous_messaging_enabled = True
            for account in accounts:
                account.autonomous_messaging_enabled = True
                account.autonomous_rollout_percentage = rollout_percentage
                account.revision += 1
            modes = [ConversationMode.AI_DRAFT_ONLY.value]
            if release_human_active:
                modes.append(ConversationMode.HUMAN_ACTIVE.value)
            result = await session.execute(
                select(ConversationRecord)
                .where(
                    ConversationRecord.organization_id == organization.id,
                    ConversationRecord.mode.in_(modes),
                )
                .with_for_update()
            )
            conversations = list(result.scalars())
            now = datetime.now(UTC)
            released_human_control_count = 0
            for conversation in conversations:
                if conversation.mode == ConversationMode.HUMAN_ACTIVE.value:
                    active_assignment = await session.scalar(
                        select(ConversationAssignmentRecord)
                        .where(
                            ConversationAssignmentRecord.conversation_id == conversation.id,
                            ConversationAssignmentRecord.released_at.is_(None),
                        )
                        .with_for_update()
                    )
                    if active_assignment is not None:
                        active_assignment.released_at = now
                    released_human_control_count += 1
                conversation.mode = ConversationMode.AI_ACTIVE.value
                conversation.version += 1
                conversation.updated_at = now
            session.add(
                AuditEventRecord(
                    organization_id=organization.id,
                    event_type="AUTONOMOUS_MESSAGING_PILOT_CONFIGURED",
                    outcome="SUCCESS",
                    target_type="organization",
                    target_id=organization.id,
                    details={
                        "rollout_percentage": rollout_percentage,
                        "active_account_count": len(accounts),
                        "activated_conversation_count": len(conversations),
                        "released_human_control_count": released_human_control_count,
                    },
                )
            )
        return len(accounts), len(conversations), released_human_control_count
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--rollout-percentage", type=int, default=100)
    parser.add_argument(
        "--release-human-active",
        action="store_true",
        help=(
            "Explicitly release all human-controlled conversations in this development "
            "organization."
        ),
    )
    args = parser.parse_args()
    configure_asyncio_for_psycopg()
    accounts, conversations, released = asyncio.run(
        configure(
            args.organization_slug,
            args.rollout_percentage,
            release_human_active=args.release_human_active,
        )
    )
    print(
        f"Enabled {args.rollout_percentage}% rollout for {accounts} account(s); "
        f"activated {conversations} conversation(s); released {released} human-controlled "
        "conversation(s)."
    )


if __name__ == "__main__":
    main()
