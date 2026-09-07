import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ad_ops.domains.identity.persistence import SqlAlchemyUnitOfWorkFactory
from ad_ops.domains.identity.seed import seed_system_rbac
from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg
from ad_ops.infrastructure.config import get_settings


async def run() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        uow_factory = SqlAlchemyUnitOfWorkFactory(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        await seed_system_rbac(uow_factory)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    configure_asyncio_for_psycopg()
    asyncio.run(run())
