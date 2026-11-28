"""Fixed-window rate limiter unit tests."""

from __future__ import annotations

from app.core.rate_limit import InMemoryRateLimiter


async def test_in_memory_limiter_enforces_limit_per_key() -> None:
    limiter = InMemoryRateLimiter()
    assert (await limiter.hit("u1:chat", 2, 60)).allowed
    assert (await limiter.hit("u1:chat", 2, 60)).allowed
    denied = await limiter.hit("u1:chat", 2, 60)
    assert denied.allowed is False
    assert denied.retry_after >= 1
    assert (await limiter.hit("u2:chat", 2, 60)).allowed


async def test_in_memory_limiter_close() -> None:
    limiter = InMemoryRateLimiter()
    await limiter.hit("k", 1, 60)
    await limiter.close()
    assert (await limiter.hit("k", 1, 60)).allowed
