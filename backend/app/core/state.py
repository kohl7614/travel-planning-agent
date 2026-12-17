"""
状态机里存的所有字段（TravelState）
用 TypedDict 声明字段类型，个别字段用 Annotated 挂上自己的合并规则
"""
from typing import Annotated, Literal, Optional
from typing_extensions import TypedDict, NotRequired
from langchain.agents import AgentState

# ============== 枚举 ==============

PlanningStep = Literal[
    "requirement_collection",
    "destination_recommendation",
    "transport_planning",
    "accommodation_planning",
    "food_planning",
    "itinerary_generation",
    "budget_summarization",
]

TravelStyle = Literal[
    "relaxation",
    "culture",
    "adventure",
    "food"
]

BudgetLevel = Literal[
    "economy",
    "comfort",
    "luxury"
]

TransportType = Literal[
    "flight",
    "train",
    "driving",
    "local"
]

AccommodationType = Literal[
    "star_hotel",
    "economy_hotel",
    "hostel",
    "youth_hostel"
]

FoodType = Literal[
    "specialty",
    "chain",
    "local"
]


# ============== 用户需求 ==============

class UserRequirement(TypedDict):
    """用户的出行需求"""
    departure_city: str
    destination: str
    departure_date: str
    travel_days: int
    adult_count: int
    children_count: int
    budget_min: Optional[float]
    budget_max: Optional[float]
    budget_level: BudgetLevel
    travel_styles: list[TravelStyle]
    special_needs: Optional[str]
    # 表单上已经勾好的选项，跟需求一起存下来，后面的步骤就不用再问一遍
    transport_types: NotRequired[list[str]]
    food_preferences: NotRequired[list[str]]
    accommodation_types: NotRequired[list[str]]


# ============== 产出的结果 ==============

class ItineraryDay(TypedDict):
    """一天的行程"""
    day_number: int
    activities: list[str]
    meals: list[str]
    accommodation: str


class BudgetBreakdown(TypedDict):
    """预算明细"""
    transport: float
    accommodation: float
    food: float
    attractions: float
    attractions_source: NotRequired[str]
    misc: float
    total: float


# ============== 自定义合并规则 ==============

CLEAR = "__CLEAR__"

def _keep_last_non_none(current, new):
    """itinerary / itinerary_body / budget 这几个结果字段的合并规则：写 None 不会把旧值冲掉

    LangGraph 默认一个字段在同一步里只能写一次。一个步骤里有时好几个工具同时改它
    （一个写空值、一个写结果），默认规则会直接报错：
        InvalidUpdateError: At key 'budget': Can receive only one value per step
    换成这条规则以后，None 当作"没改"，不会把算好的结果冲掉。
    真要清空就写 CLEAR，这样"没改"和"清空"能分开。
    """
    if isinstance(new, str) and new == CLEAR:
        return None
    return current if new is None else new


def _last_write_wins(current, new):
    """current_step 的合并规则：同一步被写了好几次，就用最后写的那个

    默认规则下，两个工具同时推进步骤会直接报错：
        InvalidUpdateError: At key 'current_step': Can receive only one value per step
    改成这样以后不报错，按写入顺序取后一个。
    注意不能改成"取更靠后的那一步"：回退工具就是要往前写的，那样回退就失效了。

    这里不打日志：LangGraph 每次写 current_step 都会调这个函数，current 是存着的旧值，
    正常的"交通步 → 住宿步"也长成 current != new，分不出是不是并发。
    （以前在这里打过"并发写入"警告，结果每次正常推进都打两条——工具节点后面的路由会先预演一遍合并）
    """
    return current if new is None else new


# ============== 主状态 ==============

class TravelState(AgentState):
    """
    旅行规划的全部状态

    继承 AgentState，自带 messages（对话消息列表）等通用字段
    """

    # ========== 流程 ==========
    current_step: NotRequired[Annotated[PlanningStep, _last_write_wins]]
    # 是不是"全程交给 AI 自动确认"。record_requirement_tool 按表单写进来，中间件按它渲染提示词
    auto_confirm: NotRequired[bool]

    # ========== 用户输入 ==========
    user_requirement: NotRequired[UserRequirement]

    # ========== 用户选好的 ==========
    selected_destination: NotRequired[str]
    selected_transport: NotRequired[TransportType]
    selected_accommodation_types: NotRequired[list[AccommodationType]]
    selected_food_types: NotRequired[list[FoodType]]
    # 选好的每一段交通、每一城的酒店（给人看的文字）
    selected_transport_legs: NotRequired[list[str]]
    selected_hotels: NotRequired[list[str]]
    # 每一段交通选了哪一班：段名（"北京→上海"）→ 车次文字。行程步写返程用
    leg_selections: NotRequired[dict[str, str]]

    # ========== 最终结果 ==========
    # 挂了上面的合并规则，同一步里有人写空值也不会把结果冲掉
    itinerary: NotRequired[Annotated[list[ItineraryDay], _keep_last_non_none]]
    itinerary_body: NotRequired[Annotated[list[dict], _keep_last_non_none]]
    budget: NotRequired[Annotated[BudgetBreakdown, _keep_last_non_none]]

    # ========== 其他 ==========
    user_id: NotRequired[str]
    # 这一轮前端带来的结构化表单（schemas.message.TripForm）；没带就是 None。record_requirement_tool 以它为准
    trip_form: NotRequired[Optional[dict]]

    # 和 leg_selections / selected_hotels 一起写：那两个存给人看的文字，这两个存纯数字给代码算预算。
    # 这样预算就不用从展示文字里抠价格（文案一改，抠价就悄悄失效了）
    leg_prices: NotRequired[dict[str, float]]
    stay_prices: NotRequired[dict[str, float]]
    # 过了目的地步以后用户提到新城市、没说清楚是加进行程还是换掉：先记在这里，由代码问一句（destination_wish_service）
    pending_destination: NotRequired[Optional[dict]]
