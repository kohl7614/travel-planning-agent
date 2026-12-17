"""
推进步骤的工具：记录需求、选定目的地、选定餐饮。模型调一次，状态机就往前走一步

交通和住宿不在这里：那两步由代码查好候选，手动模式发卡片给用户选，自动模式由代码代选，
选完直接写状态（见 capabilities/ 下的几个 *_flow.py）。
行程和预算工具在 itinerary_tools.py，回退工具在 rollback_tools.py
"""
from datetime import datetime
from langchain.tools import tool, ToolRuntime
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from app.core.state import TravelState, UserRequirement
from app.utils.logger import app_logger
from typing import Optional

def _apply_trip_form(form: dict | None, args: dict) -> tuple[dict, dict]:
    """前端表单（trip_form）里填了的项以表单为准，没填的（None、空字符串、空列表）用模型传的

    返回 (合并后的参数, 被表单改掉的项 {参数名: (模型传的, 表单的)})。
    以前没有结构化表单，只能从消息文字里解析"旅行天数：4天""我想去……旅行"去核对模型，现在前端直接把值传过来
    """
    if not form:
        return args, {}
    # 表单里有值就用表单的，否则用模型传的
    merged = {k: (form[k] if form.get(k) not in (None, "", []) else v) for k, v in args.items()}
    return merged, {k: (args[k], merged[k]) for k in args if args[k] != merged[k]}


def _budget_level(budget_min: float, budget_max: float) -> str:
    """预算档位由代码按人均区间算：区间中点 <3000 经济、<8000 舒适、其余高端；上限是 0（表单「15000 以上」）时按下限算

    状态机记需求、快速通道同步进状态机都用这一个函数。以前快速通道自己按"上限"算，同一张 3000-8000 的表单，
    状态机记成舒适型，快速通道记成高端型
    """
    lo, hi = float(budget_min or 0), float(budget_max or 0)
    mid = (lo + hi) / 2 if hi > 0 else lo
    return "economy" if mid < 3000 else "comfort" if mid < 8000 else "luxury"


def _refuse(runtime, text: str) -> Command:
    """不记录、不推进，只把原因告诉模型"""
    # 只写 messages：模型看到原因会自己改，状态机不动
    return Command(update={"messages": [ToolMessage(content=text, tool_call_id=runtime.tool_call_id)]})

# ============== 1. 记录需求 ==============

@tool
def record_requirement_tool(
        # 出发城市
        departure_city: str,
        # 出发日期
        departure_date: str,
        # 玩几天
        travel_days: int,
        # 预算下限（元/人）
        budget_min: float,
        # 预算上限（元/人）
        budget_max: float,
        # 旅行风格
        travel_styles: list[str],
        # 特殊需求（可选）
        special_needs: str = "",
        # 成人数（默认 1）
        adult_count: Optional[int] = 1,
        # 儿童数（12 岁以下）
        children_count: Optional[int] = 0,
        # 目的地（可选）
        destination: Optional[str] = None,
        # 表单勾了"全程交给 AI 自动确认"就传 True，没勾保持 False
        auto_confirm: bool = False,
        # 表单上勾的交通方式（可多选，可为空）
        transport_types: Optional[list[str]] = None,
        # 表单上勾的餐饮偏好（可多选，可为空）
        food_preferences: Optional[list[str]] = None,
        # 表单上勾的住宿档位（可多选，可为空）
        accommodation_types: Optional[list[str]] = None,

        runtime: ToolRuntime[None, TravelState] = None
) -> Command:
    """
    记录用户的旅行需求，然后进入目的地推荐步骤。

    参数说明：
    - departure_city: 出发城市（必填）
    - destination: 目的地（可选）
    - departure_date: 出发日期，格式 YYYY-MM-DD，如 "2025-08-01"
    - travel_days: 出行天数，如 5
    - adult_count: 成人数量
    - children_count: 儿童数量（12 岁以下）
    - budget_min: 预算下限（元/人）
    - budget_max: 预算上限（元/人）
    - travel_styles: 旅行风格列表，可选值：["relaxation", "culture", "adventure", "food"]
    - special_needs: 特殊需求（可选），如 "需要无障碍设施"
    """

    # 前端带了结构化表单就以表单为准。模型偶尔会读错（比如自己算出"多城至少 6 天"，把 4 天改成 6 天），
    # 天数一错，后面住宿、预算、行程全跟着错。没带表单（普通聊天里说的需求）就用模型传的
    _args, _changed = _apply_trip_form((runtime.state or {}).get("trip_form"), dict(
        # 把模型传的参数打包成字典，和表单比
        departure_city=departure_city, departure_date=departure_date, travel_days=travel_days,
        # 预算、风格等等
        budget_min=budget_min, budget_max=budget_max, travel_styles=travel_styles, special_needs=special_needs,
        # 人数、目的地、自动确认
        adult_count=adult_count, children_count=children_count, destination=destination, auto_confirm=auto_confirm,
        # 交通、餐饮、住宿
        transport_types=transport_types, food_preferences=food_preferences, accommodation_types=accommodation_types))
    if _changed:
        app_logger.warning(f"⚠️ 需求以前端表单为准（模型传的 → 表单）：{_changed}")
    # 下面几行把合并后的结果放回各个变量
    departure_city, departure_date, travel_days = _args["departure_city"], _args["departure_date"], _args["travel_days"]
    # 预算和风格
    budget_min, budget_max, travel_styles = _args["budget_min"], _args["budget_max"], _args["travel_styles"]
    # 特殊需求和人数
    special_needs, adult_count, children_count = _args["special_needs"], _args["adult_count"], _args["children_count"]
    # 目的地、自动确认、交通方式
    destination, auto_confirm, transport_types = _args["destination"], _args["auto_confirm"], _args["transport_types"]
    # 饮食和住宿偏好
    food_preferences, accommodation_types = _args["food_preferences"], _args["accommodation_types"]

    # 记一下这次记录的需求
    app_logger.info(f"记录用户需求: {departure_city} {departure_date}, {travel_days}天, 预算 {budget_min}-{budget_max}")

    # 出发城市必须有：每一段交通（去程、城际、返程）都是从它算出来的。
    # 交通步没有能补记出发城市的工具，所以缺了就得在这一步问清楚
    if not str(departure_city or "").strip():
        return _refuse(runtime, "❌ 还不知道从哪个城市出发，请先问用户出发城市，再记录需求")

    # 检查日期格式
    try:
        _dep_day = datetime.strptime(departure_date, "%Y-%m-%d").date()
    except ValueError:
        return _refuse(runtime, "❌ 日期格式错误，请使用 YYYY-MM-DD 格式，如 2025-08-01")
    # 已经过去的日期在这里就拦住：日期写进状态以后，后面每一段都按它去查。
    # 高铁那边有日期检查，航班和酒店没有，查回来的可能是过期数据，还会被当成实时结果给用户选
    if _dep_day < datetime.now().date():
        # 出发日期已经过了：拒绝，让模型去问用户
        return _refuse(runtime, f"❌ 出发日期 {departure_date} 已经过去了，请先和用户确认出发日期（今天或之后）再记录")

    # 至少玩 1 天（快速通道也是这么要求的）。天数是 0 的话，住宿、车票日期、预算全都算不出来
    if int(travel_days or 0) < 1:
        # 天数不合法：拒绝
        return _refuse(runtime, f"❌ 旅行天数 {travel_days} 不合法，请先和用户确认要玩几天（至少 1 天）再记录")

    # 人数由代码兜底：参数声明允许 null，模型没问到人数时会传 null。以前 null 原样存进状态，下面拼回执的
    # adult_count + children_count 就抛 TypeError；人数为 0 时，预算工具按人数做除法也会出错。至少 1 个成人
    adult_count = max(int(adult_count or 0), 1)
    children_count = max(int(children_count or 0), 0)

    # 预算档位由代码按区间算，不让模型填。上限是 0（表单「15000 以上」，没有上限）时按下限算，
    # 以前按 (15000 + 0) / 2 = 7500 算成了舒适型
    budget_level = _budget_level(budget_min, budget_max)

    requirement = UserRequirement(
        departure_city=departure_city,
        destination=destination,
        departure_date=departure_date,
        travel_days=travel_days,
        adult_count=adult_count,
        children_count=children_count,
        budget_min=budget_min,
        budget_max=budget_max,
        budget_level=budget_level,
        travel_styles=travel_styles,
        special_needs=special_needs if special_needs else None,
        # 表单上勾好的选项一起存，后面的步骤看到已经选过就不再问
        transport_types=transport_types or [],
        food_preferences=food_preferences or [],
        accommodation_types=accommodation_types or [],
    )

    app_logger.info(
        f"需求预选项: auto_confirm={auto_confirm} "
        f"transport={transport_types} food={food_preferences} hotel={accommodation_types}"
    )

    return Command(update={
        "messages": [
            ToolMessage(
                content=f"需求已记录！\n"
                        f"出发日期：{departure_date}\n"
                        f"{travel_days} 天 | {adult_count + children_count} 人\n"
                        f"预算：{budget_min}-{budget_max} 元/人（{budget_level}级）\n"
                        f"风格：{', '.join(travel_styles)}",
                tool_call_id=runtime.tool_call_id
            )
        ],
        "user_requirement": requirement,
        # 确认模式写进状态，中间件、编排层都读这一份
        "auto_confirm": auto_confirm,
        "current_step": "destination_recommendation"
    })

# ============== 2. 选定目的地 ==============

@tool
def select_destination_tool(
        destination: str,
        runtime: ToolRuntime[None, TravelState] = None
) -> Command:
    """
    记录用户确定的目的地，然后进入交通规划步骤。

    参数说明：
    - destination: 目的地名称。单目的地如 "西安"；多目的地按游览顺序用顿号连接，
      如 "杭州、深圳"（多城串联时**必须传完整城市串**，只传第一个城市会导致丢城）
    """

    app_logger.info(f"用户选择目的地: {destination}")

    # 目的地是空的就不推进：交通段和住宿站都是按它算的，空着进下一步什么都查不了
    if not str(destination or "").strip():
        return _refuse(runtime, "❌ 目的地是空的，请先和用户确定目的地再调用本工具")

    # 多城天数不够就不让确认。以前到第 6 步提交行程才拦，用户已经把交通、住宿都选完了
    from app.core.trip_schedule import day_floor
    # 取需求，runtime 为空时给空字典
    _req = (runtime.state or {}).get("user_requirement") or {} if runtime is not None else {}
    _cities, _need = day_floor(str(_req.get("departure_city") or ""), destination)
    _days = int(_req.get("travel_days") or 0)
    if _need and _days < _need:
        return _refuse(runtime, (
            # 说清楚差多少
            f"❌ {len(_cities)} 个目的地至少需要 {_need} 天，用户现在是 {_days} 天，目的地先不确认。"
            # 告诉模型该让用户做什么
            f"请用户决定：加天数（请用户直接说\"改成 N 天\"，系统会自动改好），或者减少目的地后再调用本工具。"))

    return Command(update={
        "messages": [
            ToolMessage(
                content=f"目的地已确认：{destination}",
                tool_call_id=runtime.tool_call_id
            )
        ],
        "selected_destination": destination,
        "current_step": "transport_planning"
    })


# ============== 5. 选定餐饮偏好 ==============

@tool
def select_food_tool(
        food_types: list[str],
        runtime: ToolRuntime[None, TravelState] = None
) -> Command:
    """
    记录用户选择的餐饮偏好（可多选），然后进入行程生成步骤。

    参数说明：
    - food_types: 餐饮类型列表，可选值：["specialty", "chain", "local"]
    """

    app_logger.info(f"用户选择餐饮类型: {food_types}")

    valid_types = {"specialty", "chain", "local"}
    if not all(t in valid_types for t in food_types):
        return _refuse(runtime, f"❌ 餐饮类型无效，请从以下选择：{', '.join(valid_types)}")

    type_labels = {
        "specialty": "🍽️ 特色美食",
        "chain": "🍔 连锁快餐",
        "local": "🥘 本地小吃"
    }

    selected_labels = [type_labels[t] for t in food_types]

    return Command(update={
        "messages": [
            ToolMessage(
                content=f"餐饮偏好已确认：{', '.join(selected_labels)}",
                tool_call_id=runtime.tool_call_id
            )
        ],
        "selected_food_types": food_types,
        "current_step": "itinerary_generation"
    })
