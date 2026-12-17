"""Shared async Redis client for conversation locks, pending state and caches."""
from __future__ import annotations

import redis.asyncio as aioredis

from app.config import settings
from app.utils.logger import app_logger

_client: aioredis.Redis | None = None
_unavailable = False


def redis_enabled() -> bool:
    """Whether the configured backend should try Redis."""
    return settings.cache_backend.strip().lower() != "memory"


def mark_redis_unavailable(exc: Exception) -> None:
    """Stop retrying Redis after a transport error and degrade to process-local state."""
    global _unavailable
    if not _unavailable:
        app_logger.warning(
            "Redis 不可用，会话锁和缓存降级为进程内实现：{}: {}",
            type(exc).__name__, exc,
        )
    _unavailable = True


def get_async_redis() -> aioredis.Redis | None:
    """Return the shared async client, or None when Redis is disabled/unavailable."""
    global _client
    if not redis_enabled() or _unavailable:
        return None
    if _client is None:
        _client = aioredis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
    return _client


async def ping_async_redis() -> bool:
    """Ping at startup and mark Redis unavailable if it cannot be reached."""
    client = get_async_redis()
    if client is None:
        return False
    try:
        await client.ping()
        return True
    except Exception as exc:
        mark_redis_unavailable(exc)
        return False


async def close_async_redis() -> None:
    """Close the shared client at application shutdown."""
    global _client
    if _client is not None:
        close = getattr(_client, "aclose", None) or _client.close
        await close()
        _client = None
