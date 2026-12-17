"""改天数：用户说"改成 5 天""多玩一天"时，由代码改需求里的天数，并把跟着天数走的东西一起作废

天数一变，返程那天、每座城住几晚、行程、预算全都跟着变（都由 trip_schedule 按天数算），旧的车次和酒店不能留着用。所以：
- 只认用户原话（intent.requested_days），模型传的天数不算数；
- 多城天数下限照样卡（trip_schedule.day_floor），排不下就不改，如实告诉用户；
- 已经过了交通步的，回到交通步：清掉车次、酒店、行程、预算（交通方式保留），按新日期重新查；还没选交通的只改天数；
- 在 Agent 跑之前由代码一次写完状态，和 transport_switch_service 一个做法，模型不参与。
以前是模型调 summarize_budget_tool 传 travel_days 就地改：行程按新天数排，已订的返程车次、酒店日期还是旧的，
预算的住宿费却按新天数的晚数算
"""
from typing import Any

from app.core.metrics import TRAVEL_DAYS_CHANGES
from app.utils.logger import app_logger

# 还没选交通的步骤：改了天数也没有要作废的
_NO_BOOKING_STEPS = ("destination_recommendation", "transport_planning")
# 已经按天数订过东西的步骤：要回到交通步
_BOOKED_STEPS = ("accommodation_planning", "food_planning", "itinerary_generation", "budget_summarization")


def plan_days_change(state: dict, content: str) -> tuple[dict | None, str]:
    """纯函数：返回 (要写进状态的内容, 给用户看的那句话)。不用改返回 (None, "")；拦下了返回 (None, 拦下的原因)"""
    from app.services.transport_switch_service import _SYNTH_PREFIXES
    step = str(state.get("current_step") or "")
    text = str(content or "").strip()
    if step not in _NO_BOOKING_STEPS + _BOOKED_STEPS or text.startswith(_SYNTH_PREFIXES):
        return None, ""
    from app.core.intent import requested_days
    from app.core.trip_schedule import day_floor
    req = dict(state.get("user_requirement") or {})
    old = int(req.get("travel_days") or 0)
    new = requested_days(text, old)
    if new is None or new == old:
        return None, ""
    cities, need = day_floor(str(req.get("departure_city") or ""),
                             # 目的地优先用选定的
                             str(state.get("selected_destination") or req.get("destination") or ""))
    if new < max(need, 1):
        TRAVEL_DAYS_CHANGES.labels("refused").inc()
        why = f"{len(cities)} 个目的地至少需要 {need} 天" if need else "行程至少 1 天"
        # 不改，并告诉用户
        return None, f"⚠️ 天数没有改：{why}，改成 {new} 天排不下，仍按 {old} 天安排。可以换个天数，或者减少目的地。"
    req["travel_days"] = new
    update: dict = {"user_requirement": req}
    if step in _NO_BOOKING_STEPS:
        return update, f"好的，行程天数已从 {old} 天改为 {new} 天。"
    from app.core.state import CLEAR
    from app.tools.rollback_tools import ALL_STEPS, STEP_STATE_FIELDS, _CLEAR_BY_MARK
    for s in ALL_STEPS[ALL_STEPS.index("transport_planning"):]:
        for f in STEP_STATE_FIELDS.get(s, []):
            update[f] = CLEAR if f in _CLEAR_BY_MARK else None
    update.pop("selected_transport", None)
    update["current_step"] = "transport_planning"
    # 说明为什么作废
    return update, (f"好的，行程天数已从 {old} 天改为 {new} 天。之前选好的车次和酒店是按 {old} 天的日期订的，"
                    # 提示语接上一行
                    f"和新天数对不上，已经作废；下面按新日期重新查询交通，选好后再重新选住宿、生成行程。")


# 执行改天数：写状态、记指标、返回说明
async def apply_days_change(agent: Any, config: dict, state: dict, content: str) -> tuple[str, bool]:
    """Agent 跑之前调：要改就一次写进状态。返回 (给用户看的那句话, 状态改了没有)；写失败只记日志，这一轮照常跑"""
    update, note = plan_days_change(state, content)
    if update is None:
        return note, False
    try:
        from app.services.state_writer import write_state
        await write_state(agent, config, update)
    except Exception as exc:
        TRAVEL_DAYS_CHANGES.labels("error").inc()
        app_logger.warning(f"⚠️ 改天数写状态失败（本轮按原天数继续）：{exc}")
        return "", False
    rescheduled = "current_step" in update
    TRAVEL_DAYS_CHANGES.labels("rescheduled" if rescheduled else "updated").inc()
    # 记一条
    app_logger.info(f"📅 改天数：{(state.get('user_requirement') or {}).get('travel_days')} → "
                    f"{update['user_requirement']['travel_days']} 天"
                    # 有没有回到交通步
                    f"{'，已回到交通步重新查询（车次、酒店、行程、预算作废）' if rescheduled else ''}"
                    f"（用户原话：{str(content)[:40]}）")
    return note, True
