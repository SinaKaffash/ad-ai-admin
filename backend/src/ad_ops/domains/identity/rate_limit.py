from redis.asyncio import Redis


class RedisLoginRateLimiter:
    """A conservative fixed-window limiter; Redis is coordination, not identity truth."""

    def __init__(self, client: Redis, *, attempts: int = 8, window_seconds: int = 900) -> None:
        self._client = client
        self._attempts = attempts
        self._window_seconds = window_seconds

    async def is_allowed(self, key: str) -> bool:
        value = await self._client.get(self._redis_key(key))
        return value is None or int(value) < self._attempts

    async def record_failure(self, key: str) -> None:
        redis_key = self._redis_key(key)
        async with self._client.pipeline(transaction=True) as pipeline:
            pipeline.incr(redis_key)
            pipeline.expire(redis_key, self._window_seconds)
            await pipeline.execute()

    async def clear(self, key: str) -> None:
        await self._client.delete(self._redis_key(key))

    @staticmethod
    def _redis_key(key: str) -> str:
        return f"auth:login-failures:{key}"
