"""Dependency readiness probes.

The probes report only component names and status. Exceptions are logged by class, while
credentials and endpoint details never enter the public response.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import boto3
import redis.asyncio as redis
from botocore.config import Config as BotoConfig
from kombu import Connection
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from ad_ops.infrastructure.config import Settings

logger = logging.getLogger(__name__)
ProbeStatus = Literal["ok", "failed"]


@dataclass(frozen=True, slots=True)
class ReadinessProbe:
    name: str
    check: Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    ready: bool
    checks: dict[str, ProbeStatus]


class ReadinessService:
    def __init__(self, probes: tuple[ReadinessProbe, ...], timeout_seconds: float) -> None:
        self._probes = probes
        self._timeout_seconds = timeout_seconds

    async def check(self) -> ReadinessResult:
        results = await asyncio.gather(*(self._run_probe(probe) for probe in self._probes))
        checks = dict(results)
        return ReadinessResult(
            ready=all(status == "ok" for status in checks.values()), checks=checks
        )

    async def _run_probe(self, probe: ReadinessProbe) -> tuple[str, ProbeStatus]:
        try:
            await asyncio.wait_for(probe.check(), timeout=self._timeout_seconds)
        except Exception as exc:
            logger.warning(
                "readiness probe failed",
                extra={"fields": {"component": probe.name, "error_type": type(exc).__name__}},
            )
            return probe.name, "failed"
        return probe.name, "ok"


class DependencyResources:
    """Long-lived clients used by readiness and closed during app shutdown."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.database: AsyncEngine = create_async_engine(
            settings.database_url.get_secret_value(), pool_pre_ping=True
        )
        self.session_factory = async_sessionmaker(self.database, expire_on_commit=False)
        self.redis: redis.Redis = redis.from_url(  # type: ignore[no-untyped-call]
            settings.redis_url.get_secret_value()
        )
        self.s3 = None
        if settings.object_storage_backend == "s3":
            self.s3 = boto3.client(
                "s3",
                endpoint_url=settings.s3_endpoint_url,
                region_name=settings.s3_region,
                aws_access_key_id=settings.s3_access_key.get_secret_value(),
                aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
                config=BotoConfig(
                    connect_timeout=settings.readiness_timeout_seconds,
                    read_timeout=settings.readiness_timeout_seconds,
                    retries={"max_attempts": 0},
                ),
            )

    def readiness_service(self) -> ReadinessService:
        probes = [
            ReadinessProbe("postgres", self._check_postgres),
            ReadinessProbe("redis", self._check_redis),
            ReadinessProbe("object_storage", self._check_object_storage),
        ]
        if self._settings.task_backend == "rabbitmq":
            probes.insert(1, ReadinessProbe("rabbitmq", self._check_rabbitmq))
        return ReadinessService(
            probes=tuple(probes),
            timeout_seconds=self._settings.readiness_timeout_seconds,
        )

    async def close(self) -> None:
        await self.database.dispose()
        await self.redis.aclose()

    async def _check_postgres(self) -> None:
        async with self.database.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def _check_redis(self) -> None:
        if not await self.redis.ping():
            raise ConnectionError("Redis ping returned false")

    async def _check_rabbitmq(self) -> None:
        await asyncio.to_thread(self._rabbitmq_connect)

    def _rabbitmq_connect(self) -> None:
        with Connection(
            self._settings.rabbitmq_url.get_secret_value(),
            connect_timeout=self._settings.readiness_timeout_seconds,
        ) as connection:
            connection.ensure_connection(max_retries=0)

    async def _check_object_storage(self) -> None:
        if self._settings.object_storage_backend == "local":
            await asyncio.to_thread(self._ensure_local_storage)
            return
        assert self.s3 is not None
        await asyncio.to_thread(self.s3.head_bucket, Bucket=self._settings.s3_bucket)

    def _ensure_local_storage(self) -> None:
        path = Path(self._settings.local_storage_path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".readiness"
        probe.touch(exist_ok=True)
        probe.unlink(missing_ok=True)
