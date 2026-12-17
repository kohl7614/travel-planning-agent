"""Agent 跑之前由代码写状态（改天数、换目的地）共用的写法"""
from typing import Any


async def write_state(agent: Any, config: dict, update: dict) -> None:
    """写一次状态。快速通道同步完以后，这个会话的状态是直接写进去的、图一次都没跑过，再写一次 LangGraph 推断不出
    "算谁写的"，会报 Ambiguous update；这时按模型节点再写一次（和图跑完一轮后它自己推断出来的一样，下一步不会被排上任何节点）
    """
    try:
        await agent.aupdate_state(config, update)
    except Exception as exc:
        if "Ambiguous update" not in str(exc):
            raise
        await agent.aupdate_state(config, update, as_node="model")
