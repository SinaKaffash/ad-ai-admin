"""Explicitly configure a development organization's Telegram autonomous-reply rollout."""

import argparse
import asyncio
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.conversations.entities import ConversationMode
from ad_ops.domains.conversations.persistence import ConversationRecord
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings


async def configure(organization_slug: str, rollout_percentage: int) -> tuple[int, int]:
    """Enable an explicit pilot rollout and activate its existing draft conversations."""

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
            result = await session.execute(
                select(ConversationRecord)
                .where(
                    ConversationRecord.organization_id == organization.id,
                    ConversationRecord.mode == ConversationMode.AI_DRAFT_ONLY.value,
                )
                .with_for_update()
            )
            conversations = list(result.scalars())
            now = datetime.now(UTC)
            for conversation in conversations:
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
                    },
                )
            )
        return len(accounts), len(conversations)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--rollout-percentage", type=int, default=100)
    args = parser.parse_args()
    configure_asyncio_for_psycopg()
    accounts, conversations = asyncio.run(
        configure(args.organization_slug, args.rollout_percentage)
    )
    print(
        f"Enabled {args.rollout_percentage}% rollout for {accounts} account(s); "
        f"activated {conversations} conversation(s)."
    )


if __name__ == "__main__":
    main()
