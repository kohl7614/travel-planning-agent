"""Conversation-level lock: Redis across workers, asyncio.Lock as local fallback."""
from __future__ import annotations

import asyncio
import uuid
import weakref

from app.config import settings
from app.core.redis_async import get_async_redis, mark_redis_unavailable
from app.utils.logger import app_logger

_LOCAL_LOCKS: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


class ConversationLockTimeout(RuntimeError):
    """同一会话的处理排队超过等待上限。"""


_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""


def _local_lock(conversation_id: str) -> asyncio.Lock:
    lock = _LOCAL_LOCKS.get(conversation_id)
    if lock is None:
        lock = asyncio.Lock()
        _LOCAL_LOCKS[conversation_id] = lock
    return lock


class _RedisConversationLock:
    """SET NX PX + token + Lua release; a renewal task keeps long turns alive."""

    def __init__(self, conversation_id: str, wait_seconds: float | None = None) -> None:
        self.conversation_id = conversation_id
        self.key = f"zhixing:lock:conversation:{conversation_id}"
        self.token = uuid.uuid4().hex
        self.ttl_ms = max(30, settings.conversation_lock_ttl_seconds) * 1000
        self.wait_seconds = (
            wait_seconds if wait_seconds is not None
            else max(0.0, float(settings.conversation_lock_wait_seconds))
        )
        self._redis = None
        self._renew_task: asyncio.Task | None = None
        self._fallback: asyncio.Lock | None = None

    async def _acquire_local(self) -> None:
        lock = _local_lock(self.conversation_id)
        try:
            await asyncio.wait_for(lock.acquire(), timeout=self.wait_seconds)
        except TimeoutError as exc:
            raise ConversationLockTimeout("当前会话正在处理中，请稍后再试") from exc
        self._fallback = lock

    async def __aenter__(self):
        redis = get_async_redis()
        if redis is None:
            await self._acquire_local()
            return self
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.wait_seconds
        try:
            while not await redis.set(self.key, self.token, nx=True, px=self.ttl_ms):
                if loop.time() >= deadline:
                    raise ConversationLockTimeout("当前会话正在处理中，请稍后再试")
                await asyncio.sleep(0.2)
        except ConversationLockTimeout:
            raise
        except Exception as exc:
            mark_redis_unavailable(exc)
            await self._acquire_local()
            return self
        self._redis = redis
        self._renew_task = asyncio.create_task(self._renew())
        return self

    async def _renew(self) -> None:
        interval = max(1.0, self.ttl_ms / 3000)
        while True:
            await asyncio.sleep(interval)
            try:
                kept = await self._redis.eval(
                    _RENEW_SCRIPT, 1, self.key, self.token, str(self.ttl_ms)
                )
                if not kept:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                mark_redis_unavailable(exc)
                return

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._fallback is not None:
            self._fallback.release()
            return
        if self._renew_task is not None:
            self._renew_task.cancel()
            try:
                await self._renew_task
            except asyncio.CancelledError:
                pass
        try:
            await self._redis.eval(_RELEASE_SCRIPT, 1, self.key, self.token)
        except Exception as exc:
            app_logger.warning("释放会话锁失败（将由 TTL 过期回收）：{}", exc)


def conversation_lock(
        conversation_id: str, wait_seconds: float | None = None
) -> _RedisConversationLock:
    """Async context manager used as `async with conversation_lock(id): ...`."""
    return _RedisConversationLock(conversation_id, wait_seconds=wait_seconds)
