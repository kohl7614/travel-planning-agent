"""判断用户这句话要干什么：要不要走规划，前端要显示哪几个技能

用 ChatTongyi.with_structured_output 直接拿到结构化结果，不用自己从文字里抠 JSON。
结果只用在两个地方：1. 发给前端的 skills 状态帧  2. 决定走不走规划 Agent
"""
from pydantic import BaseModel, Field
from langchain_community.chat_models import ChatTongyi

from app.config import settings
from app.utils.logger import app_logger

# 技能列表（就是前端 skills 帧能显示的那几种，和规划 Agent 能做的事对应）
SKILL_CATALOG = [
    "search_destination_guide(目的地攻略)", "flight_query(航班查询)",
    "train_query(高铁查询)", "hotel_query(酒店住宿)",
    "food_recommendation(美食推荐)", "weather_query(天气查询)",
    "map_navigation(地图导航)", "itinerary_planning(行程规划)",
]


class SelectedSkill(BaseModel):
    """前端 skills 帧里的一项（字段名和前端约定好了，不能改）"""
    skill_name: str = Field(description="技能唯一标识，取自技能目录括号前的英文名")
    title: str = Field(description="技能展示标题，中文")
    desc: str = Field(description="一句话说明本轮用该技能做什么，中文")


class RouterResult(BaseModel):
    """意图判断的结果"""
    # description 会被放进提示词里：它是写给模型看的判断规则，不是给人看的注释
    is_itinerary_planning: bool = Field(description="用户是否在请求生成/修改行程规划")
    inference_log: str = Field(description="意图判断的推导过程，中文，供前端展示")
    skills: list[SelectedSkill] = Field(description="本轮预计用到的技能，闲聊时为空列表")


_ROUTER_PROMPT = (
    "你是旅行助手的意图路由器。判断用户消息是否为行程规划请求，"
    "并从技能目录中选出本轮预计用到的技能。\n"
    f"技能目录：{'、'.join(SKILL_CATALOG)}\n"
    "注意：闲聊、问候不算行程规划，技能列表留空；"
    "但对正在收集需求/制定行程的对话中的回答（如确认、补充信息、"
    "选择目的地等），必须视为行程规划的延续，is_itinerary_planning 应为 true。"
)


async def chat_route(content: str, history: list[str] | None = None) -> dict | BaseModel:
    """判断意图，顺便挑出要显示的技能

    history：最近几轮对话（用户和助手都有），用户只回"确认"这种短话时，靠它接上前面的需求收集。
    以前只看这一条消息，需求收集到一半就被当成闲聊了
    """
    prompt = _ROUTER_PROMPT
    if history:
        # 带上最近几条对话：这样用户只回一句"确认"，也能看出是在接着做规划
        prompt += "\n\n最近对话记录（供上下文参考）：\n" + "\n".join(history)
    prompt += f"\n\n用户消息：{content}"

    llm = ChatTongyi(
        model=settings.qwen_model_name,
        api_key=settings.dashscope_api_key,
        temperature=0,
    )
    # 这一行做了四件事：把 schema 放进提示词 → 让模型按函数调用的格式返回 → 自动检查 → 变成 RouterResult
    structured = llm.with_structured_output(RouterResult)
    result = await structured.ainvoke(prompt)
    # 记下判断结果，排查走错路时看这条
    app_logger.info(f"路由结果: planning={result.is_itinerary_planning}, skills={[s.skill_name for s in result.skills]}")
    return result
