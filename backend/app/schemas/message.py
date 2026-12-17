"""
消息相关的 Pydantic 模型
"""
from typing import Optional

from pydantic import BaseModel, Field


class TripForm(BaseModel):
    """前端规划表单的结构化字段，和 content 里那段文字是同一份内容

    带上它，后端直接用这里的值记需求（状态机）、组需求（快速通道），不再让模型从文字里读，也不用代码去解析文字。
    取值和 UserRequirement 一致：交通 train/flight/driving，餐饮 specialty/chain/local，
    住宿 star_hotel/economy_hotel/hostel/youth_hostel，风格 relaxation/culture/adventure/food
    """
    departure_city: str = Field(..., min_length=1)
    departure_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    travel_days: int = Field(..., ge=1)
    destination: str = ""
    adult_count: int = Field(default=1, ge=1)
    children_count: int = Field(default=0, ge=0)
    budget_min: float = Field(default=0, ge=0)
    budget_max: float = Field(default=0, ge=0)
    transport_types: list[str] = Field(default_factory=list)
    travel_styles: list[str] = Field(default_factory=list)
    food_preferences: list[str] = Field(default_factory=list)
    accommodation_types: list[str] = Field(default_factory=list)
    special_needs: str = ""
    auto_confirm: bool = False


class MessageSendRequest(BaseModel):
    """发消息的请求体：会话 id 放在 body 里（路径就是 /api/v1/messages）"""
    conversation_id: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    # 提交规划表单时带上；普通聊天不带。不带时后端照旧由模型读 content
    form: Optional[TripForm] = None
