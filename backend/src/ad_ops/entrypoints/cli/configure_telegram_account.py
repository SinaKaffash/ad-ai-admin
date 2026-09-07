"""Attach secret references to an existing messaging account.

Usage: python -m ad_ops.entrypoints.cli.configure_telegram_account ACCOUNT_ID env:BOT_TOKEN_ENV
The webhook secret is read interactively so it does not enter shell history.
"""

import argparse
import asyncio
import getpass
import re
from uuid import UUID

from sqlalchemy import select

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.catalog.persistence import MessagingAccountRecord
from ad_ops.domains.identity.security import HmacTokenProtector
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings
from ad_ops.infrastructure.readiness import DependencyResources

WEBHOOK_SECRET = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
SECRET_REFERENCE = re.compile(r"^env:[A-Z][A-Z0-9_]{0,127}$")


async def configure(account_id: UUID, token_secret_ref: str, webhook_secret: str) -> None:
    if SECRET_REFERENCE.fullmatch(token_secret_ref) is None:
        raise ValueError("token secret reference must use env:UPPERCASE_VARIABLE_NAME")
    if WEBHOOK_SECRET.fullmatch(webhook_secret) is None:
        raise ValueError("webhook secret must be 1-256 characters from A-Z, a-z, 0-9, _ and -")
    settings = get_settings()
    resources = DependencyResources(settings)
    try:
        async with resources.session_factory() as session:
            account = await session.scalar(
                select(MessagingAccountRecord).where(MessagingAccountRecord.id == account_id)
            )
            if account is None:
                raise ValueError("messaging account was not found")
            account.bot_token_secret_ref = token_secret_ref
            account.webhook_secret_digest = HmacTokenProtector(
                settings.telegram_webhook_hmac_key.get_secret_value()
            ).digest(webhook_secret)
            account.revision += 1
            session.add(
                AuditEventRecord(
                    organization_id=account.organization_id,
                    event_type="TELEGRAM_ACCOUNT_CREDENTIALS_CONFIGURED",
                    outcome="SUCCESS",
                    target_type="messaging_account",
                    target_id=account.id,
                    details={"token_reference_scheme": "env"},
                )
            )
            await session.commit()
    finally:
        await resources.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("account_id", type=UUID)
    parser.add_argument("token_secret_ref")
    args = parser.parse_args()
    secret = getpass.getpass("Telegram webhook secret: ")
    configure_asyncio_for_psycopg()
    asyncio.run(configure(args.account_id, args.token_secret_ref, secret))


if __name__ == "__main__":
    main()
