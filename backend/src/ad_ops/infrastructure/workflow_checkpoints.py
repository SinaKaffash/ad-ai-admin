"""Hardened LangGraph PostgreSQL checkpointer construction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


@asynccontextmanager
async def postgres_workflow_checkpointer(
    sqlalchemy_database_url: str,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Use migrated checkpoint tables and disallow arbitrary msgpack module restoration."""

    connection_url = sqlalchemy_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    serializer = JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=())
    async with AsyncPostgresSaver.from_conn_string(
        connection_url, pipeline=True, serde=serializer
    ) as saver:
        yield saver
