"""一轮对话的事件管道

Agent 往里放事件，SSE 接口从里面读。放进去的顺序就是前端收到的顺序：skills → assistant* → itinerary_plans → done → 关闭。
一个事件流对应一条消息（SSE 里流关了，这次响应就结束了）
"""
import asyncio
from app.core.events import AgentEvent

_CLOSE = object()


class EventStream:
    """一个异步队列：生产的一方 push，消费的一方 async for"""

    def __init__(self) -> None:
        """一轮对话一条队列，不设上限"""
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def attach_task(self, task: asyncio.Task) -> None:
        """记录生产这条流的后台任务，客户端断开时可以取消它。"""
        self._task = task

    def cancel(self) -> None:
        """SSE 消费端提前结束时取消后台生成。重复调用/任务已结束都安全。"""
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def push(self, event: AgentEvent) -> None:
        """放一条事件进去。用的是 put_nowait（同步的），在流式回调这种同步代码里也能直接调"""
        # 同步放进去：队列没有上限，put_nowait 不会卡住，在同步回调里也能直接调
        self._queue.put_nowait(event)

    def close(self) -> None:
        """生产的一方说"放完了"，消费的一方读到这里就结束"""
        self._queue.put_nowait(_CLOSE)

    def __aiter__(self) -> "EventStream":
        """自己就是迭代器，消费方直接 async for"""
        return self

    async def __anext__(self) -> AgentEvent:
        """取下一条；取到结束标记就停下"""
        item = await self._queue.get()
        # 用 is 比是不是同一个对象，不用 == 比值：业务数据再像也不会被当成"结束了"
        if item is _CLOSE:
            raise StopAsyncIteration
        return item
