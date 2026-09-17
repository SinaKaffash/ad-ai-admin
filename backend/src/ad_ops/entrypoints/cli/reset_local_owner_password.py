"""Reset a development organization's owner password through a local console."""

import argparse
import asyncio
import getpass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.audit.persistence import AuditEventRecord
from ad_ops.domains.identity.persistence import (
    RoleAssignmentRecord,
    RoleRecord,
    SessionRecord,
    UserRecord,
)
from ad_ops.domains.identity.security import Argon2idPasswordVerifier, validate_password
from ad_ops.domains.organizations.persistence import OrganizationRecord
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--email", required=True)
    return parser.parse_args()


async def reset(*, organization_slug: str, email: str, password: str) -> int:
    """Reset one active owner's password and revoke only that owner's sessions."""

    validate_password(password)
    settings = get_settings()
    if settings.environment != "development":
        raise ValueError("This local recovery command is available only in development")
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        async with async_sessionmaker(engine)() as session, session.begin():
            row = (
                await session.execute(
                    select(OrganizationRecord, UserRecord)
                    .join(
                        RoleAssignmentRecord,
                        RoleAssignmentRecord.organization_id == OrganizationRecord.id,
                    )
                    .join(RoleRecord, RoleRecord.id == RoleAssignmentRecord.role_id)
                    .join(UserRecord, UserRecord.id == RoleAssignmentRecord.user_id)
                    .where(
                        OrganizationRecord.slug == organization_slug.strip().lower(),
                        UserRecord.email == email.strip().lower(),
                        RoleRecord.code == "OWNER",
                        RoleAssignmentRecord.revoked_at.is_(None),
                    )
                    .with_for_update()
                )
            ).one_or_none()
            if row is None:
                raise ValueError(
                    "an active owner matching this organization and email was not found"
                )
            organization, user = row
            now = datetime.now(UTC)
            user.password_hash = Argon2idPasswordVerifier().hash(password)
            user.password_changed_at = now
            revoked = await session.execute(
                update(SessionRecord)
                .where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
                .values(revoked_at=now, revocation_reason="LOCAL_OWNER_PASSWORD_RESET")
            )
            session.add(
                AuditEventRecord(
                    organization_id=organization.id,
                    actor_user_id=user.id,
                    event_type="IDENTITY_LOCAL_OWNER_PASSWORD_RESET",
                    outcome="SUCCESS",
                    target_type="user",
                    target_id=user.id,
                    details={"revoked_session_count": int(revoked.rowcount or 0)},
                    occurred_at=now,
                )
            )
            return int(revoked.rowcount or 0)
    finally:
        await engine.dispose()


def main() -> None:
    args = arguments()
    password = getpass.getpass("New owner password (12-128 characters): ")
    confirmation = getpass.getpass("Confirm new owner password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    configure_asyncio_for_psycopg()
    revoked = asyncio.run(
        reset(
            organization_slug=args.organization_slug,
            email=args.email,
            password=password,
        )
    )
    print(f"Password reset completed; revoked {revoked} existing session(s).")


if __name__ == "__main__":
    main()
