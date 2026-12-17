"""Short-lived direct-query slots, shared through Redis or kept process-local."""
from __future__ import annotations

import json
import time
from collections import OrderedDict

from app.core.redis_async import get_async_redis, mark_redis_unavailable


class DirectPendingStore:
    """Per-conversation pending query slots with TTL and a bounded memory fallback."""

    def __init__(self, ttl_seconds: int = 1800, capacity: int = 1000) -> None:
        self.ttl_seconds = ttl_seconds
        self.capacity = capacity
        self._memory: OrderedDict[str, tuple[dict, float]] = OrderedDict()

    @staticmethod
    def _key(conversation_id: str) -> str:
        return f"zhixing:direct_pending:{conversation_id}"

    def _memory_get(self, conversation_id: str) -> dict | None:
        item = self._memory.get(conversation_id)
        if item is None:
            return None
        value, expires_at = item
        if expires_at < time.monotonic():
            self._memory.pop(conversation_id, None)
            return None
        return value

    def _memory_set(self, conversation_id: str, value: dict) -> None:
        self._memory.pop(conversation_id, None)
        self._memory[conversation_id] = (value, time.monotonic() + self.ttl_seconds)
        while len(self._memory) > self.capacity:
            self._memory.popitem(last=False)

    async def get(self, conversation_id: str) -> dict | None:
        if not conversation_id:
            return None
        redis = get_async_redis()
        if redis is not None:
            try:
                raw = await redis.get(self._key(conversation_id))
                return json.loads(raw) if raw else None
            except Exception as exc:
                mark_redis_unavailable(exc)
        return self._memory_get(conversation_id)

    async def set(self, conversation_id: str, value: dict) -> None:
        if not conversation_id:
            return
        redis = get_async_redis()
        if redis is not None:
            try:
                await redis.set(
                    self._key(conversation_id),
                    json.dumps(value, ensure_ascii=False),
                    ex=self.ttl_seconds,
                )
                return
            except Exception as exc:
                mark_redis_unavailable(exc)
        self._memory_set(conversation_id, value)

    async def pop(self, conversation_id: str) -> None:
        if not conversation_id:
            return
        redis = get_async_redis()
        if redis is not None:
            try:
                await redis.delete(self._key(conversation_id))
                return
            except Exception as exc:
                mark_redis_unavailable(exc)
        self._memory.pop(conversation_id, None)


pending_store = DirectPendingStore()
