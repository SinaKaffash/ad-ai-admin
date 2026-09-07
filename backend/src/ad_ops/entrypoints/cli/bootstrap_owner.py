import argparse
import asyncio
import getpass

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.identity.persistence import SqlAlchemyUnitOfWorkFactory
from ad_ops.domains.identity.security import Argon2idPasswordVerifier
from ad_ops.domains.identity.service import BootstrapOwnerService
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create an organization and its first owner; password is prompted securely."
    )
    parser.add_argument("--organization-slug", required=True)
    parser.add_argument("--organization-name", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--timezone", default="Asia/Tehran")
    return parser.parse_args()


async def run(args: argparse.Namespace, password: str) -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        service = BootstrapOwnerService(
            SqlAlchemyUnitOfWorkFactory(async_sessionmaker(engine, expire_on_commit=False)),
            Argon2idPasswordVerifier(),
        )
        organization_id, user_id = await service.create(
            organization_slug=args.organization_slug,
            organization_name=args.organization_name,
            timezone=args.timezone,
            email=args.email,
            display_name=args.display_name,
            password=password,
        )
        print(f"Created organization {organization_id} and owner {user_id}.")
    finally:
        await engine.dispose()


def main() -> None:
    args = arguments()
    password = getpass.getpass("Owner password (12-128 characters): ")
    confirmation = getpass.getpass("Confirm owner password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    configure_asyncio_for_psycopg()
    asyncio.run(run(args, password))


if __name__ == "__main__":
    main()
