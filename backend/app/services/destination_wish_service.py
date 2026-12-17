"""目的地步里用户点名换城市（"我想换地方了，想去石家庄"）：由代码把需求里的目的地改好，再让 Agent 跑

目的地步还没确认目的地（selected_destination 是空的），代码补天气、算多城天数下限、提示词里的"需求里的目的地"
都读 user_requirement.destination。用户在这一步改了主意，这个字段不改的话，回复里补的还是旧城市的天气。
只认用户原话里点名的城市，还要有"想去/换成/改去……"这类说法（"上海和苏州哪个好"这种比较不算）；
"也想去苏州"是在原来的基础上加一座。和改天数、改交通方式一样，在 Agent 跑之前由代码写好
"""
from typing import Any, NamedTuple

from app.utils.logger import app_logger

_AFTER_DESTINATION = ("transport_planning", "accommodation_planning", "food_planning",
                      "itinerary_generation", "budget_summarization")


class DestinationResult(NamedTuple):
    """apply_destination_wish 的结果"""
    wrote: bool = False
    note: str = ""
    ask: str = ""
    entry: bool = False


def plan_destination_change(state: dict, content: str) -> tuple[dict | None, str, bool]:
    """过了目的地步以后（交通、住宿、行程、预算）用户提到要去新城市

    返回 (要写进状态的内容, 给用户看的那句话, 是不是这一轮先问清楚、不让模型跑)；不处理返回 (None, \"\", False)。
    - 说清楚是加（\"也去/加上/增加到整个行程\"）还是换（\"换成/只去/换个地方\"）：回到目的地步，需求里的目的地改成加完或换完的，
      车次、酒店、行程、预算作废；这一轮模型接着在目的地步介绍城市，代码补天气、写天数提醒；
    - 没说清楚（\"我想去河北石家庄玩了\"）：行程先不动，记下这座城，由代码问一句是加进去还是换掉；
    - 上一轮问过，这一轮回答\"增加到整个行程\"\"换成石家庄\"\"加吧\"：按回答处理；\"多玩2天吧\"这种加天数的也算加
      （问的时候说的就是\"加进去还得再加天数\"）；答的是别的，就把记下的城市清掉，照常跑。
    - 说的是某一天（\"把第5天改成去石家庄\"）：不算说清楚了，先问一句，不能一句话把整趟车票酒店作废。
    以前这种话全交给模型：它让用户回\"从头来\"；用户回\"增加到整个行程\"，它把原来的行程又交了一遍，石家庄没加进去
    """
    # 放函数里 import
    from app.core.intent import (DEST_ADD_WORDS, DEST_REPLACE_WORDS, _hit, detect_intent, mentions_day, named_cities,
                                 pending_answer, requested_days, wants_new_destination)
    from app.core.trip_schedule import _split_cities, day_floor
    from app.services.transport_switch_service import _SYNTH_PREFIXES
    text = str(content or "").strip()
    req = dict(state.get("user_requirement") or {})
    # 不在这些步骤、没需求，或者是代码拼的话
    if state.get("current_step") not in _AFTER_DESTINATION or not req or text.startswith(_SYNTH_PREFIXES):
        return None, "", False
    dep = str(req.get("departure_city") or "")
    # 现在的目的地
    current = _split_cities(str(state.get("selected_destination") or req.get("destination") or ""))
    pending = list((state.get("pending_destination") or {}).get("cities") or [])
    named = [c for c in named_cities(text, dep) if c != dep]
    new = [c for c in named if c not in current]
    # 判断是加还是换
    mode = "add" if _hit(text, DEST_ADD_WORDS) else \
        "replace" if _hit(text, DEST_REPLACE_WORDS) or detect_intent(text).wants_back("destination") else ""
    days = int(req.get("travel_days") or 0)
    if pending:
        asked_days = requested_days(text, days)
        if asked_days is not None and not named:
            # 问的时候说了\"加进去还得再加天数\"，加天数就是在答这句话；减天数不是。\"改成6天吧\"的\"改成\"说的是天数，不是换目的地。
            # 以前\"多玩2天吧\"被当成没接：石家庄清掉，车票按两座城查，模型却把石家庄写进了行程；\"改成6天吧\"更糟，整趟换成了石家庄
            mode = "add" if asked_days > days else ""
        elif not mode:
            mode = pending_answer(text)
    elif mentions_day(text):
        mode = ""
    cities = new or (pending if mode else [])
    if not cities:
        return ({"pending_destination": None}, "", False) if pending else (None, "", False)
    if mode:
        # 算出新的目的地
        target = current + [c for c in cities if c not in current] if mode == "add" else (named if new else pending)
        req["destination"] = "、".join(target)
        from app.core.state import CLEAR
        from app.tools.rollback_tools import ALL_STEPS, STEP_STATE_FIELDS, _CLEAR_BY_MARK
        # 回到目的地步，并清掉待回答
        update: dict = {"user_requirement": req, "current_step": "destination_recommendation", "pending_destination": None}
        for s in ALL_STEPS[ALL_STEPS.index("destination_recommendation"):]:
            for f in STEP_STATE_FIELDS.get(s, []):
                update[f] = CLEAR if f in _CLEAR_BY_MARK else None
        # 告诉用户改好了，之前的作废
        return update, (f"好的，目的地改为{'、'.join(target)}。之前按{'、'.join(current)}选好的车次、酒店和行程已经作废，"
                        f"下面先确认目的地，再按新路线重新查交通和住宿。"), False
    if not wants_new_destination(text):
        return ({"pending_destination": None}, "", False) if pending else (None, "", False)
    both = current + new
    _, need = day_floor(dep, "、".join(both))
    # 不够就提醒
    more = f"加进去的话 {len(both)} 座城市至少需要 {need} 天，现在是 {days} 天，还得再加天数。" if need and days < need else ""
    return {"pending_destination": {"cities": new}}, (
        # 问用户要加还是换
        f"您现在的行程是去{'、'.join(current)}。想把{'、'.join(new)}加进这次行程（{' → '.join([dep] + both + [dep])}），"
        # 告诉用户怎么回答
        f"还是换成只去{'、'.join(new)}？{more}回复「加进去」或「换成{'、'.join(new)}」就行。"), True


def plan_destination_wish(state: dict, content: str) -> dict | None:
    """纯函数：要改就返回要写进状态的内容，不改返回 None"""
    from app.core.intent import DEST_ADD_WORDS, _hit, named_cities, wants_new_destination
    from app.core.trip_schedule import _split_cities
    from app.services.transport_switch_service import _SYNTH_PREFIXES
    text = str(content or "").strip()
    req = dict(state.get("user_requirement") or {})
    # 不在目的地步、没需求，或者是代码拼的话
    if state.get("current_step") != "destination_recommendation" or not req or text.startswith(_SYNTH_PREFIXES):
        return None
    if not wants_new_destination(text):
        return None
    new = named_cities(text, str(req.get("departure_city") or ""))
    if not new:
        return None
    current = _split_cities(str(req.get("destination") or ""))
    if _hit(text, DEST_ADD_WORDS):
        new = current + [c for c in new if c not in current]
    if new == current:
        return None
    req["destination"] = "、".join(new)
    return {"user_requirement": req}


# 执行改目的地：写状态、返回结果
async def apply_destination_wish(agent: Any, config: dict, state: dict, content: str) -> DestinationResult:
    """Agent 跑之前调：目的地步里换城市，或者过了目的地步以后要加 / 换城市。写失败只记日志，这一轮照常跑"""
    from langchain_core.messages import AIMessage, HumanMessage
    if state.get("current_step") == "destination_recommendation":
        update, note, ask = plan_destination_wish(state, content), "", False
    else:
        update, note, ask = plan_destination_change(state, content)
    if update is None:
        return DestinationResult()
    if ask:
        # 连同消息一起写进状态
        update = {**update, "messages": [HumanMessage(content=content), AIMessage(content=note)]}
    try:
        from app.services.state_writer import write_state
        await write_state(agent, config, update)
    except Exception as exc:
        app_logger.warning(f"⚠️ 改目的地写状态失败（本轮按原目的地继续）：{exc}")
        return DestinationResult()
    old = (state.get("user_requirement") or {}).get("destination")
    new = (update.get("user_requirement") or {}).get("destination")
    if ask:
        # 记一条
        app_logger.info(f"📍 用户提到新城市 {update['pending_destination']['cities']}，没说加还是换，先问一句（不让模型跑）")
        return DestinationResult(wrote=True, ask=note)
    if new is None:
        app_logger.info("📍 上一轮问的\"加还是换\"用户没接，记下的城市清掉")
        return DestinationResult(wrote=True)
    app_logger.info(f"📍 目的地 {old!r} → {new!r}"
                    # 有没有回到目的地步
                    f"{'（回到目的地步，车次、酒店、行程、预算作废）' if 'current_step' in update else ''}"
                    f"（用户原话：{str(content)[:40]}）")
    return DestinationResult(wrote=True, note=note, entry=True)
