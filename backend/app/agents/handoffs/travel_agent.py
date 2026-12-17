"""
旅行规划 Agent：一个 Agent 加上步骤中间件，跑完整个规划流程
"""
from langchain.agents import create_agent
from app.core.state import TravelState
from app.core.checkpointer import get_checkpointer
from app.core.store import get_store
from app.utils.llm_factory import get_qwen_llm
from app.core.middleware import StepConfigMiddleware
from app.agents.handoffs.step_config import get_step_config
from app.utils.logger import app_logger


def get_llm():
    """主对话用的千问模型（参数只在 llm_factory 里维护一份）"""
    return get_qwen_llm()


def _all_step_tools(step_config: dict) -> list:
    """把各步骤用到的工具合在一起（按名字去重）

    create_agent 要一张"所有可能被调用的工具"的总表，模型发起调用时按名字在这张表里找工具来执行。
    直接从各步骤的工具表合出来，就不用再手抄一份、改了一边忘了另一边。
    没给任何步骤的工具（比如 12306 查车票）也就不在表里，模型凭空写出调用也执行不了
    """
    tools: dict = {}
    for cfg in step_config.values():
        for t in cfg["tools"]:
            tools.setdefault(t.name, t)
    return list(tools.values())


async def create_travel_agent():
    """建一个旅行规划 Agent（每轮对话都会建一次，状态存在 checkpointer 里，所以不会丢）"""

    app_logger.info("创建 Travel Agent...")

    step_config = await get_step_config()
    agent = create_agent(
        model=get_llm(),
        tools=_all_step_tools(step_config),
        state_schema=TravelState,
        middleware=[StepConfigMiddleware(step_config)],
        checkpointer=await get_checkpointer(),
        store=await get_store(),
    )

    app_logger.info("✅ Travel Agent 创建完成")

    return agent
