"""前后端共用的事件格式

Agent 这边只管产出事件（一个 dict），不关心是用 SSE 还是别的方式发出去；
发给前端时再由接口层把事件写成 SSE 的一帧：data: {"role", "content", "code"?}

role 的取值是和前端约定好的，两边都不能自己改名。
"""
from typing import Any, TypedDict


class AgentEvent(TypedDict):
    """一条事件"""
    role: str
    content: Any
    code: int | None


# 事件类型（就是前端读的 role 字段）
ROLE_ASSISTANT = "assistant"
ROLE_SKILLS = "skills"
# 聊天里的交互卡片 {"skill_name","data"}：前端按 skill_name 找到对应组件，把卡片画在聊天流里。
# 和上面的 skills 不一样，这一帧带着完整数据，用户要在卡片上点选
ROLE_SKILL_UI = "skill_ui"
ROLE_ITINERARY = "itinerary_plans"
ROLE_DONE = "done"
ROLE_ERROR = "error"
ROLE_END = "end"


def make_event(role: str, content: Any = None, code: int | None = None) -> AgentEvent:
    """拼一条事件"""
    return {"role": role, "content": content, "code": code}
