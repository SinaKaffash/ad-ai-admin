"""SQLAlchemy database primitives shared by domain-owned persistence adapters."""

from sqlalchemy.ext.asyncio import AsyncAttrs, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase


class Base(AsyncAttrs, DeclarativeBase):
    pass


SessionFactory = async_sessionmaker[AsyncSession]


def load_model_metadata() -> None:
    """Import domain persistence modules so Alembic sees their tables."""

    from ad_ops.domains.advertisements import persistence as _advertisements  # noqa: F401
    from ad_ops.domains.ai_runtime import persistence as _ai_runtime  # noqa: F401
    from ad_ops.domains.audit import persistence as _audit  # noqa: F401
    from ad_ops.domains.catalog import content_persistence as _content  # noqa: F401
    from ad_ops.domains.catalog import persistence as _catalog  # noqa: F401
    from ad_ops.domains.conversations import persistence as _conversations  # noqa: F401
    from ad_ops.domains.identity import persistence as _identity  # noqa: F401
    from ad_ops.domains.inventory import persistence as _inventory  # noqa: F401
    from ad_ops.domains.orders import persistence as _orders  # noqa: F401
    from ad_ops.domains.organizations import persistence as _organizations  # noqa: F401
    from ad_ops.domains.publishing import persistence as _publishing  # noqa: F401
