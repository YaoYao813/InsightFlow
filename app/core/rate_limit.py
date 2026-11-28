"""Fixed-window rate limiting with Redis or an in-process fallback."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Protocol

from redis import asyncio as redis

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int = 0


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int, window_seconds: int) -> RateLimitDecision: ...

    async def close(self) -> None: ...


class InMemoryRateLimiter:
    """Per-process fallback for local development and tests."""

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[int, int]] = {}
        self._lock = asyncio.Lock()

    async def hit(self, key: str, limit: int, window_seconds: int) -> RateLimitDecision:
        bucket = int(time.time() // window_seconds)
        async with self._lock:
            stored_bucket, count = self._buckets.get(key, (bucket, 0))
            if stored_bucket != bucket:
                stored_bucket, count = bucket, 0
            count += 1
            self._buckets[key] = (stored_bucket, count)
        if count > limit:
            retry_after = window_seconds - int(time.time() % window_seconds)
            return RateLimitDecision(allowed=False, retry_after=max(1, retry_after))
        return RateLimitDecision(allowed=True)

    async def close(self) -> None:
        self._buckets.clear()


class RedisRateLimiter:
    """Shared fixed-window limiter; fails open if Redis is unavailable."""

    def __init__(self, redis_url: str) -> None:
        self.redis_url = redis_url
        self._client: redis.Redis | None = None

    def _get_client(self) -> redis.Redis:
        if self._client is None:
            self._client = redis.from_url(
                self.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5
            )
        return self._client

    async def hit(self, key: str, limit: int, window_seconds: int) -> RateLimitDecision:
        bucket = int(time.time() // window_seconds)
        bucket_key = f"{key}:{bucket}"
        try:
            count, ttl = await self._get_client().eval(_SCRIPT, 1, bucket_key, window_seconds)
        except Exception:  # noqa: BLE001 - availability over enforcement
            logger.warning("rate limiter unavailable; allowing request", exc_info=True)
            return RateLimitDecision(allowed=True)
        if int(count) > limit:
            return RateLimitDecision(allowed=False, retry_after=max(1, int(ttl)))
        return RateLimitDecision(allowed=True)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def build_rate_limiter(settings: Settings) -> RateLimiter:
    if settings.redis_url:
        return RedisRateLimiter(settings.redis_url)
    return InMemoryRateLimiter()
