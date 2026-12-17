"""Fixed-window rate limiter shared through Redis, with a process-local fallback."""
from __future__ import annotations

import time

from fastapi import HTTPException, status

from app.config import settings
from app.core.redis_async import get_async_redis, mark_redis_unavailable

_MEMORY: dict[str, tuple[float, int]] = {}

_INCR_AND_EXPIRE = """
local current = redis.call('incr', KEYS[1])
if current == 1 then
    redis.call('expire', KEYS[1], ARGV[1])
end
return current
"""


def _memory_hit(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = time.monotonic()
    started, count = _MEMORY.get(key, (now, 0))
    if now - started >= window_seconds:
        started, count = now, 0
    count += 1
    _MEMORY[key] = (started, count)
    retry_after = max(1, int(window_seconds - (now - started)))
    return count <= limit, retry_after


async def enforce_rate_limit(key: str, limit: int, window_seconds: int = 60) -> None:
    """Raise HTTP 429 when the caller exceeds the fixed-window limit."""
    if not settings.rate_limit_enabled or limit <= 0:
        return

    redis = get_async_redis()
    retry_after = window_seconds
    if redis is not None:
        try:
            redis_key = f"zhixing:ratelimit:{key}"
            count = await redis.eval(_INCR_AND_EXPIRE, 1, redis_key, window_seconds)
            ttl = await redis.ttl(redis_key)
            retry_after = max(1, int(ttl)) if ttl and ttl > 0 else window_seconds
            allowed = count <= limit
        except Exception as exc:
            mark_redis_unavailable(exc)
            allowed, retry_after = _memory_hit(key, limit, window_seconds)
    else:
        allowed, retry_after = _memory_hit(key, limit, window_seconds)

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="请求过于频繁，请稍后再试",
            headers={"Retry-After": str(retry_after)},
        )
