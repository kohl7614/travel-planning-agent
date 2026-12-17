"""回退工具：用户说"换个目的地 / 交通改一下 / 预算太高"时回到对应的步骤，并把后面步骤的数据一起清掉

真正干活的是 _go_back 这一个函数；下面 7 个 go_back_to_* 是给模型用的入口，
工具名和说明就是写给模型看的"什么时候该用我"
"""
from langchain.tools import tool, ToolRuntime
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from app.core.state import CLEAR
from app.utils.logger import app_logger
from app.core.intent import detect_intent


# 全部步骤，按先后顺序
ALL_STEPS = [
    "requirement_collection",
    "destination_recommendation",
    "transport_planning",
    "accommodation_planning",
    "food_planning",
    "itinerary_generation",
    "budget_summarization",
]


STEP_LABELS = {
    "requirement_collection": "需求收集",
    "destination_recommendation": "目的地推荐",
    "transport_planning": "交通规划",
    "accommodation_planning": "住宿规划",
    "food_planning": "餐饮规划",
    "itinerary_generation": "行程生成",
    "budget_summarization": "预算汇总",
}


# 每一步产出的状态字段。回退到某一步时，这一步和它后面所有步骤的字段都要清掉
STEP_STATE_FIELDS = {
    "requirement_collection": ["user_requirement"],
    "destination_recommendation": ["selected_destination"],
    # 交通步产生的字段
    "transport_planning": ["selected_transport", "selected_transport_legs", "leg_selections", "leg_prices"],
    # 住宿步产生的字段
    "accommodation_planning": ["selected_accommodation_types", "selected_hotels", "stay_prices"],
    "food_planning": ["selected_food_types"],
    "itinerary_generation": ["itinerary", "itinerary_body"],
    "budget_summarization": ["budget"],
}

# 这三个字段挂了"写 None 不算数"的合并规则（见 core/state.py），要写 CLEAR 才能真正清空
_CLEAR_BY_MARK = {"itinerary", "itinerary_body", "budget"}


def _go_back(runtime, target_step: str, reason: str) -> Command:
    """回到 target_step，并清掉这一步和后面所有步骤的数据

    一定要连后面的一起清：比如回到交通步换了方式，旧的行程、预算还留着的话，
    后面渲染出来的内容就和新交通对不上了
    """
    current_step = (runtime.state or {}).get("current_step", "unknown")
    app_logger.info(f"执行回退: {current_step} -> {target_step}，原因：{reason}")

    state_update: dict = {"current_step": target_step}
    for step in ALL_STEPS[ALL_STEPS.index(target_step):]:
        for field in STEP_STATE_FIELDS.get(step, []):
            state_update[field] = CLEAR if field in _CLEAR_BY_MARK else None

    # 回到目的地步：需求里原来写的目的地（表单上的"上海、天津"）也作废，换成用户这句话里点名的城市，没点名就空着。
    # 以前只清了 selected_destination，目的地步的天气、天数下限、提示词都退回去读需求里的旧目的地：
    # 用户说"想去福州和厦门"，回复里却补上了上海、天津的天气
    if target_step == "destination_recommendation" and (runtime.state or {}).get("user_requirement"):
        from app.core.intent import named_cities
        req = dict(runtime.state["user_requirement"])
        # 目的地换成用户这句话里提到的城市，旧目的地不留
        req["destination"] = "、".join(named_cities(_recent_human_text(runtime.state), str(req.get("departure_city") or "")))
        state_update["user_requirement"] = req
        # 记一条
        app_logger.info(f"回退到目的地步：需求里的目的地 {runtime.state['user_requirement'].get('destination')!r} → {req['destination']!r}")

    state_update["messages"] = [ToolMessage(
        # 告诉模型回到了哪一步、为什么、清了什么
        content=f"已回退到【{STEP_LABELS[target_step]}】阶段\n原因: {reason}\n已清除后续步骤的数据",
        tool_call_id=runtime.tool_call_id,
    )]
    return Command(update=state_update)


# ============== 回退前先确认用户真的说了要回退 ==============
# 需求、目的地、交通这三种回退会清掉很多已经选好的东西。模型有时会自作主张地回退，
# 所以先看用户最近一句话里有没有"换 / 改 / 重新选"之类的说法，没有就不回退

def _recent_human_text(state) -> str:
    """最近一条用户消息的文字"""
    try:
        for m in reversed((state or {}).get("messages") or []):
            if getattr(m, "type", None) == "human":
                return str(getattr(m, "content", "") or "")
    except Exception:
        pass
    return ""


def _guard_back(runtime, key: str, tool_desc: str) -> Command | None:
    """用户没明确说要回退就拒绝（返回一个拒绝的 Command）；说了就返回 None 放行"""
    text = _recent_human_text(runtime.state)
    if text and detect_intent(text).wants_back(key):
        return None
    app_logger.info(f"[guard] 用户未明确要求{tool_desc}，拒绝自动回退")
    what = {"destination": "换目的地", "transport": "换交通方式"}.get(key, "重新规划")
    return Command(update={
        "messages": [
            ToolMessage(
                content=(f"未检测到您要求『{tool_desc}』。若您确实想{what}，"
                         # 提示语接上一行
                         f"请直接在对话中说明（如『换个目的地』『重新选』），我会照办；当前继续本步骤"),
                tool_call_id=runtime.tool_call_id,
            )
        ]
    })


# ============== 给模型用的 7 个回退入口 ==============

@tool
def go_back_to_requirement(
        reason: str = "用户需要修改旅行需求",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到需求收集步骤，从头开始规划。会清掉已经收集和选好的所有内容。

    什么时候用：用户说"我想重新规划""从头开始""出发日期要改""人数不对"

    参数：
    - reason: 回退原因（可选）
    """
    # 闸门拦下就返回拒绝，放行才真正回退
    return _guard_back(runtime, "requirement", "重新规划") or _go_back(runtime, "requirement_collection", reason)


@tool
def go_back_to_destination(
        reason: str = "用户需要重新选择目的地",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到目的地推荐步骤。保留用户需求，清掉目的地和之后选好的内容。

    什么时候用：用户说"换个目的地""这个地方不想去了""有没有其他推荐""目的地选错了"

    参数：
    - reason: 回退原因（可选）
    """
    # 闸门拦下就返回拒绝，放行才真正回退
    return _guard_back(runtime, "destination", "更换目的地") or _go_back(runtime, "destination_recommendation", reason)


@tool
def go_back_to_transport(
        reason: str = "用户需要更换交通方式",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到交通规划步骤。保留需求和目的地，清掉交通和之后选好的内容。

    什么时候用：用户说"不想坐飞机了""改成高铁""还是自驾吧""交通方式重新选"

    参数：
    - reason: 回退原因（可选）
    """
    # 闸门拦下就返回拒绝，放行才真正回退
    return _guard_back(runtime, "transport", "更换交通方式") or _go_back(runtime, "transport_planning", reason)


@tool
def go_back_to_accommodation(
        reason: str = "用户需要调整住宿偏好",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到住宿规划步骤。保留需求、目的地、交通，清掉住宿和之后的内容。

    什么时候用：用户说"住宿要求改一下""想住民宿""酒店太贵了""换个住宿类型"

    参数：
    - reason: 回退原因（可选）
    """
    return _go_back(runtime, "accommodation_planning", reason)


@tool
def go_back_to_food(
        reason: str = "用户需要调整餐饮偏好",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到餐饮规划步骤。保留需求、目的地、交通、住宿，清掉餐饮和之后的内容。

    什么时候用：用户说"餐饮偏好改一下""想多吃特色美食""简单点就行"

    参数：
    - reason: 回退原因（可选）
    """
    return _go_back(runtime, "food_planning", reason)


@tool
def go_back_to_itinerary(
        reason: str = "用户需要调整行程安排",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到行程生成步骤。保留所有选择，只清掉行程和预算。

    什么时候用：用户说"行程安排不太合理""想加点景点""太累了，减少活动""重新排一下行程"

    参数：
    - reason: 回退原因（可选）
    """
    return _go_back(runtime, "itinerary_generation", reason)


@tool
def go_back_to_budget(
        reason: str = "用户需要重新计算预算",
        runtime: ToolRuntime = None
) -> Command:
    """
    回到预算汇总步骤。保留行程，只清掉预算。

    什么时候用：用户说"预算超了""重新算一下费用""看看能不能便宜点"

    参数：
    - reason: 回退原因（可选）
    """
    return _go_back(runtime, "budget_summarization", reason)


# ============== 查进度 ==============
@tool
def check_current_progress(
        runtime: ToolRuntime = None
) -> str:
    """
    查询当前规划进度，列出已完成和还没做的步骤。

    什么时候用：用户问"现在到哪一步了""还有几步""进度如何"
    """
    state = runtime.state
    current_step = state.get("current_step", "requirement_collection")

    try:
        current_index = ALL_STEPS.index(current_step)
    except ValueError:
        app_logger.warning(f"未知的当前步骤: {current_step}")
        current_index = 0

    progress_lines = ["当前规划进度", ""]
    for i, step in enumerate(ALL_STEPS):
        label = STEP_LABELS.get(step, step)
        if i < current_index:
            progress_lines.append(f"  [{i + 1}] {label} - 已完成")
        elif i == current_index:
            progress_lines.append(f"  [{i + 1}] {label} - 当前步骤")
        else:
            progress_lines.append(f"  [{i + 1}] {label} - 待完成")

    # 再列一下已经收集到的关键信息
    progress_lines.append("")
    progress_lines.append("已收集信息:")

    if state.get("user_requirement"):
        req = state["user_requirement"]
        progress_lines.append(f"  - 出发日期: {req.get('departure_date', '未设置')}")
        progress_lines.append(f"  - 出行天数: {req.get('travel_days', '未设置')} 天")
        # 人数
        progress_lines.append(f"  - 人数: {req.get('adult_count', 0)} 成人 + {req.get('children_count', 0)} 儿童")

    if state.get("selected_destination"):
        progress_lines.append(f"  - 目的地: {state['selected_destination']}")

    if state.get("selected_transport"):
        transport_labels = {"flight": "航班", "train": "高铁", "driving": "自驾"}
        progress_lines.append(
            # 查不到中文名就用原值
            f"  - 交通: {transport_labels.get(state['selected_transport'], state['selected_transport'])}")

    if state.get("selected_accommodation_types"):
        # 写上住宿类型
        progress_lines.append(f"  - 住宿: {', '.join(state['selected_accommodation_types'])}")

    if state.get("selected_food_types"):
        progress_lines.append(f"  - 餐饮: {', '.join(state['selected_food_types'])}")

    # 记一条
    app_logger.info(f"进度查询完成: 当前步骤={current_step}, 进度={current_index + 1}/{len(ALL_STEPS)}")

    # 只读，不改状态，所以直接返回文字
    return "\n".join(progress_lines)


# 所有回退相关的工具，travel_agent 注册工具时用
ALL_ROLLBACK_TOOLS = [
    go_back_to_requirement,
    go_back_to_destination,
    go_back_to_transport,
    go_back_to_accommodation,
    go_back_to_food,
    go_back_to_itinerary,
    go_back_to_budget,
    check_current_progress,
]
