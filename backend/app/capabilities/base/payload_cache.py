"""卡片候选和段签名缓存：跨进程优先用 Redis，Redis 不可用时退回进程内实现。

- PayloadCache：发卡片时存候选，用户提交时核对“选的在不在候选里”；
- SignatureCache：同一批段第二次查询时直接复用上次结果。
"""
from __future__ import annotations

import hashlib
import json
from typing import Callable, Generic, Optional, Type, TypeVar

from app.core.redis_async import get_async_redis, mark_redis_unavailable
from app.utils.logger import app_logger

T = TypeVar("T")

_CACHE_TTL_SECONDS = 3600


class PayloadCache(Generic[T]):
    """候选缓存；Redis 不可用时按会话保存在本进程内，并按容量淘汰。"""

    _DEFAULT_KEY = "_"

    def __init__(
        self,
        name: str,
        capacity: int = 128,
        model_cls: Type[T] | None = None,
        ttl_seconds: int = _CACHE_TTL_SECONDS,
    ):
        self.name = name
        self.capacity = capacity
        self.model_cls = model_cls
        self.ttl_seconds = ttl_seconds
        self._data: dict[str, T] = {}

    def _redis_key(self, key: str) -> str:
        return f"zhixing:payload:{self.name}:{key}"

    async def get(self, cache_key: Optional[str] = None) -> Optional[T]:
        key = cache_key or self._DEFAULT_KEY
        redis = get_async_redis()
        if redis is not None:
            try:
                raw = await redis.get(self._redis_key(key))
                if raw is None:
                    return None
                if self.model_cls is not None:
                    return self.model_cls.model_validate_json(raw)
                return json.loads(raw)
            except Exception as exc:
                mark_redis_unavailable(exc)
        return self._data.get(key)

    async def store(self, payload: T, cache_key: Optional[str] = None) -> None:
        key = cache_key or self._DEFAULT_KEY
        redis = get_async_redis()
        if redis is not None:
            try:
                if hasattr(payload, "model_dump_json"):
                    raw = payload.model_dump_json(by_alias=True)
                else:
                    raw = json.dumps(payload, ensure_ascii=False, default=str)
                await redis.set(self._redis_key(key), raw, ex=self.ttl_seconds)
                return
            except Exception as exc:
                mark_redis_unavailable(exc)
        self._data.pop(key, None)
        self._data[key] = payload
        if len(self._data) > self.capacity:
            self._data.pop(next(iter(self._data)))


class SignatureCache(Generic[T]):
    """同一会话、同一批段的查询结果缓存；和 PayloadCache 一样优先走 Redis。"""

    def __init__(
        self,
        name: str,
        capacity: int = 32,
        model_cls: Type[T] | None = None,
        ttl_seconds: int = _CACHE_TTL_SECONDS,
    ):
        self.name = name
        self.capacity = capacity
        self.model_cls = model_cls
        self.ttl_seconds = ttl_seconds
        self._data: dict[str, T] = {}

    def _make_key(self, conversation_id: str, sig: str) -> str:
        return f"{conversation_id}#{sig}"

    def _redis_key(self, conversation_id: str, sig: str) -> str:
        digest = hashlib.sha256(self._make_key(conversation_id, sig).encode("utf-8")).hexdigest()
        return f"zhixing:signature:{self.name}:{digest}"

    async def get(
        self,
        conversation_id: str,
        sig: str,
        is_complete: Callable[[T], bool] = lambda _p: True,
    ) -> Optional[T]:
        key = self._make_key(conversation_id, sig)
        redis = get_async_redis()
        if redis is not None:
            try:
                raw = await redis.get(self._redis_key(conversation_id, sig))
                if raw is None:
                    return None
                if self.model_cls is not None:
                    cached = self.model_cls.model_validate_json(raw)
                else:
                    cached = json.loads(raw)
                if not is_complete(cached):
                    app_logger.debug(f"[{self.name}] 缓存命中但不完整，不复用")
                    return None
                return cached
            except Exception as exc:
                mark_redis_unavailable(exc)
        cached = self._data.get(key)
        if cached is None:
            return None
        if not is_complete(cached):
            app_logger.debug(f"[{self.name}] 缓存命中但不完整，不复用")
            return None
        app_logger.info(f"🎯 [{self.name}] 命中段签名缓存")
        return cached

    async def store(
        self,
        conversation_id: str,
        sig: str,
        payload: T,
        is_complete: Callable[[T], bool] = lambda _p: True,
    ) -> None:
        if not is_complete(payload):
            app_logger.warning(f"⚠️ [{self.name}] payload 不值得缓存，不写签名缓存（留给下次重试）")
            return
        key = self._make_key(conversation_id, sig)
        redis = get_async_redis()
        if redis is not None:
            try:
                if hasattr(payload, "model_dump_json"):
                    raw = payload.model_dump_json(by_alias=True)
                else:
                    raw = json.dumps(payload, ensure_ascii=False, default=str)
                await redis.set(
                    self._redis_key(conversation_id, sig), raw, ex=self.ttl_seconds
                )
                return
            except Exception as exc:
                mark_redis_unavailable(exc)
        self._data.pop(key, None)
        self._data[key] = payload
        if len(self._data) > self.capacity:
            self._data.pop(next(iter(self._data)))
