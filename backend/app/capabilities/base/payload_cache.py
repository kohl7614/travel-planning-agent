"""两种缓存（四种卡片共用）

- PayloadCache：发卡片时存一份候选，用户提交时拿出来核对"选的在不在候选里"；
- SignatureCache：同一批段第二次查时直接用上次的结果，不再重复调外部接口。

两个都用 Generic[T] 写，T 是各卡片的 Payload 类型（TrainMultiSegmentPayload、HotelMultiSegmentPayload……），
一份代码装四种数据，类型检查器还能帮忙查错
"""
from typing import Callable, Generic, Optional, TypeVar

from app.utils.logger import app_logger

# T：某一种卡片的 Payload 类型
T = TypeVar("T")


class PayloadCache(Generic[T]):
    """提交核对用的候选缓存：按 cache_key（会话 id）分开存，几个会话同时用不会互相覆盖

    超过 capacity 就踢掉最早写进来的那条（和 SignatureCache 一样）；
    每个会话只存一条（store 会覆盖），上限比平时同时在用的会话数多得多
    """

    _DEFAULT_KEY = "_"

    def __init__(self, name: str, capacity: int = 128):
        """name 只用来打日志；capacity 是最多存几个会话"""
        self.name = name
        self.capacity = capacity
        self._data: dict[str, T] = {}

    def get(self, cache_key: Optional[str] = None) -> Optional[T]:
        """取这个会话最近一次发出去的候选，没有就返回 None"""
        return self._data.get(cache_key or self._DEFAULT_KEY)

    def store(self, payload: T, cache_key: Optional[str] = None) -> None:
        """存这个会话的候选（用户提交时拿来核对）"""
        key = cache_key or self._DEFAULT_KEY
        # 先删再写：给字典里已有的键重新赋值不会改变它的位置，不删的话，一个一直在用的会话
        # 会因为"第一次写得早"被当成最旧的先踢掉
        self._data.pop(key, None)
        self._data[key] = payload
        if len(self._data) > self.capacity:
            self._data.pop(next(iter(self._data)))


class SignatureCache(Generic[T]):
    """查询结果缓存：同一个会话、同一批段，第二次直接用上次的结果，不再重复调外部接口

    is_complete 回答"这份结果值不值得缓存"，由调用方决定，四种卡片不一样：
    - 高铁：每一段都有车才缓存。要是某段偶尔没查到也被缓存了，用户重试就永远拿到这份空结果；
    - 航班 / 自驾 / 住宿：有一段有结果就缓存。没有机场码这种段本来就查不出来，重试也没用。
    超过 capacity 就踢掉最早写进来的那条
    """

    def __init__(self, name: str, capacity: int = 32):
        """name 只用来打日志；capacity 是最多存几批查询结果"""
        self.name = name
        self.capacity = capacity
        self._data: dict[str, T] = {}

    def _make_key(self, conversation_id: str, sig: str) -> str:
        """会话 id 和段签名拼成一个 key：同一批段，不同会话也分开存"""
        return f"{conversation_id}#{sig}"

    def get(
            self,
            conversation_id: str,
            sig: str,
            is_complete: Callable[[T], bool] = lambda _p: True,
    ) -> Optional[T]:
        """取缓存：有，而且 is_complete 说值得用，才用（不然当没有，留给重新查）"""
        cached = self._data.get(self._make_key(conversation_id, sig))
        if cached is None:
            return None
        # 读：不值得复用的当成没命中，留给下一次重新查
        if not is_complete(cached):
            app_logger.debug(f"[{self.name}] 缓存命中但不完整，不复用")
            return None
        app_logger.info(f"🎯 [{self.name}] 命中段签名缓存")
        return cached

    def store(
            self,
            conversation_id: str,
            sig: str,
            payload: T,
            is_complete: Callable[[T], bool] = lambda _p: True,
    ) -> None:
        """存缓存：is_complete 说值得存才存"""
        # 写：值不值得缓存由调用方传的 is_complete 决定（高铁要每段都有，其他三种有一段就行）
        if not is_complete(payload):
            # 记一条
            app_logger.warning(f"⚠️ [{self.name}] payload 不值得缓存，不写签名缓存（留给下次重试）")
            return
        key = self._make_key(conversation_id, sig)
        self._data.pop(key, None)
        self._data[key] = payload
        if len(self._data) > self.capacity:
            self._data.pop(next(iter(self._data)))
