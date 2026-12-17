"""多段航班卡片：交通步选航班时，由这里接上状态机

和多段高铁（train_flow）一模一样，只是数据换成了航班：
  1. emit_flight_skill_ui   手动模式：同时查全部段，把卡片推给前端
  2. auto_select_flights    自动模式：不弹卡片，代码挑价格低的，然后进入住宿步
  3. apply_flight_selection 前端提交卡片：检查提交的内容，记下每段选了哪一班，进入住宿步（不检查时间）

高铁优先：高铁和航班都勾了，就走高铁卡片，这里的 flight_card_mode 返回 False
"""
from typing import Any, Optional

# 公共基座：缓存、取状态、算段号
from app.capabilities.base import SignatureCache, get_agent_and_state, leg_signature, legs_with_dates
from app.capabilities.base.transport import (
    # 查缓存、记选择、发卡片、看步骤
    cached_payload, chosen_entries, commit_legs, fill_ledger, mode_requested, push_card, step_guard,
)
from app.capabilities.flight_multi_segment.flight_agent_tool import (
    build_flight_multi_segment_payload,
    _PAYLOAD_CACHE,
    get_cached_payload,
    validate_flight_submission,
)
from app.capabilities.flight_multi_segment.flight_skill_schema import (
    FLIGHT_MULTI_SEGMENT_SKILL,
    FlightLeg,
    FlightMultiSegmentPayload,
    FlightSubmitPayload,
    FlightSubmitResult,
)
from app.capabilities.train_multi_segment.train_flow import train_mode_requested
from app.utils.logger import app_logger

# 表单里的交通方式可能是中文，也可能是模型转成的英文，两种都认
_FLIGHT_WORDS = {"flight", "航班", "飞机", "航班/飞机", "飞机/航班"}


def flight_mode_requested(state: dict) -> bool:
    """表单勾了航班，或者已经选定了航班"""
    return mode_requested(state, "flight", _FLIGHT_WORDS)


def _legs_with_dates(state: dict) -> list[FlightLeg]:
    """每一段和这一段哪天坐（日期怎么算见 base.legs_with_dates，这里只是包成 FlightLeg）"""
    # 每段一个 FlightLeg
    return [FlightLeg(from_=frm, to=to, travel_date=day) for frm, to, day in legs_with_dates(state)]


def flight_card_mode(state: dict) -> bool:
    """要不要发航班卡片：选了航班、没选高铁（高铁优先），而且至少有一段交通"""
    return (
        flight_mode_requested(state)
        # 高铁优先：两个都勾了，走高铁卡片
        and not train_mode_requested(state)
        and len(_legs_with_dates(state)) >= 1
    )

def flight_unreachable_cities(state: dict) -> list[str]:
    """航班根本没法查时，返回是哪几座城拖累的（按出现顺序去重）；只要有一段能查就返回空列表

    怎么判断：每一段都至少有一头不在 _CITY_AIRPORT 里（比如苏州没有民用机场）。
    这时 _query_one_leg 每段都会跳过不查，结果一定是空的，重试也没用。
    这样能分清"根本没法查"和"数据源这次没返回"：前一种直接改成高铁并说明，后一种提示用户稍后再试。
    只要有一段两头都有机场码，就照常发卡片，查不了的那几段在卡片上显示成灰色
    """
    from app.tools.mcp_parsers import _CITY_AIRPORT
    legs = _legs_with_dates(state)
    # 没有航段，或者至少有一段两头都有机场，就不降级
    if not legs or any(leg.from_ in _CITY_AIRPORT and leg.to in _CITY_AIRPORT for leg in legs):
        return []
    out: list[str] = []
    for leg in legs:
        for city in (leg.from_, leg.to):
            if city not in _CITY_AIRPORT and city not in out:
                out.append(city)
    return out
def _fmt_option(opt: Any) -> str:
    """把一班航班写成一行文字，比如 "CA1501 08:00-10:10 900元"，行程步直接拿来用

    有票价就写上，给人看的；预算用的是另外存的 leg_prices，不从这行字里抠。查不到票价就不写，不编
    """
    # 航班号、时刻、起降机场
    base = f"{opt.flight_no} {opt.dep_time}-{opt.arr_time} {opt.dep_airport}→{opt.arr_airport}"
    price = float(getattr(opt, "price", 0) or 0)
    return f"{base} {price:g}元" if price > 0 else base


async def emit_flight_skill_ui(
    stream: Any, conversation_id: str, state: dict
) -> tuple[Optional[FlightMultiSegmentPayload], str]:
    """手动模式：同时查全部段，把卡片推给前端

    返回 (payload, status)，调用方按 status 决定回复写什么：
      pushed    已经推了卡片
      empty     每段都没查到航班，没推卡片（要老实告诉用户）
      skipped   这次不走航班卡片（没选航班 / 同时选了高铁 / 0 段）
    """
    if not flight_card_mode(state):
        return None, "skipped"
    legs = _legs_with_dates(state)
    payload = await _payload_for(conversation_id, legs)
    if not any(seg.flight_list for seg in payload.segments):
        app_logger.warning("⚠️ 交通步多段航班全部为空，本次不下发选择卡片（避免空卡片）")
        return None, "empty"
    push_card(stream, FLIGHT_MULTI_SEGMENT_SKILL, payload,
              f"✈️ 已下发多段航班选择卡片：{len(payload.segments)} 段"
              f"（各段候选 {[len(s.flight_list) for s in payload.segments]}）")
    return payload, "pushed"


def build_lead_text(payload: Optional[FlightMultiSegmentPayload]) -> str:
    """卡片上面那句提示，固定的话，不让模型自己写"""
    n = len(payload.segments) if payload else 0
    # 告诉用户查到了
    text = (f"已为您**并行查询**到全部 {n} 段航班的实时班次（段与段同时查询，未做先后校验）。"
            f"请在下方卡片中依次选定每一段航班，确认无误后一次提交。\n")
    # 票价怎么说由代码定：有价就说有价，没价就说清楚为什么没价，
    #   免得模型自己编一个价，或者说得含糊让用户以为不要钱
    segs = list(payload.segments) if payload else []
    priced = sum(1 for s in segs for o in s.flight_list if o.price > 0)
    total = sum(len(s.flight_list) for s in segs)
    if total and priced == 0:
        # 照实说，显示"待定"
        text += "（本次票价数据源暂未返回报价，卡片内票价显示为「待定」，请以航司官方渠道为准。）\n"
    elif total and priced < total:
        text += f"（{total} 班中 {priced} 班取到实时票价，其余显示「待定」。）\n"
    return text


# 同一个会话、同一批段，后面几轮直接用查过的结果，不再重复查航班
_SIG_CACHE: SignatureCache[FlightMultiSegmentPayload] = SignatureCache("flight", model_cls=FlightMultiSegmentPayload)


def _any_has_options(payload: FlightMultiSegmentPayload) -> bool:
    """每一段要么查到了航班，要么本来就查不了（城市没有机场码），才缓存

    以前"有一段查到就缓存"：另一段如果是临时失败（MCP 包装层把失败转成说明文字，解析出 0 班），
    空段也跟着缓存，这个会话后面重试永远是空的
    """
    from app.tools.mcp_parsers import _CITY_AIRPORT
    return any(seg.flight_list for seg in payload.segments) and all(
        seg.flight_list or not (_CITY_AIRPORT.get(seg.from_) and _CITY_AIRPORT.get(seg.to))
        for seg in payload.segments)


# 查数据，优先用缓存
async def _payload_for(conversation_id: str, legs: list[FlightLeg]) -> FlightMultiSegmentPayload:
    """同一会话同一批段只查一次；每段都是空的就不缓存，下一轮再查"""
    return await cached_payload(
        _SIG_CACHE, _PAYLOAD_CACHE, conversation_id, leg_signature(legs),
        # 没命中就真的去查
        lambda: build_flight_multi_segment_payload(legs, cache_key=conversation_id), _any_has_options,
    )

def _pick_best(options: list[Any], role: str = "out", seed: int = 0) -> Optional[Any]:
    """自动模式挑一班：飞行时间 + 票价（价格未知的排在有价格的后面）加出发时段，见 base/selection.py"""
    from app.capabilities.base.selection import pick
    from app.capabilities.flight_multi_segment.flight_agent_tool import flight_option_score
    return pick(options, lambda o: o.dep_time, flight_option_score, role, seed)


async def auto_select_flights(conversation_id: str, state: dict) -> list[str]:
    """自动模式：不弹卡片，代码每段挑一班便宜的，然后进入住宿步

    返回每段选中的文字；返回空列表表示没选全、没往下走
    """
    legs = _legs_with_dates(state)
    if not legs:
        return []
    payload = await _payload_for(conversation_id, legs)
    from app.capabilities.base.selection import leg_role, seed_of
    n = len(payload.segments)
    # 每段代选一个，种子由会话和段号算
    picks = [_pick_best(list(seg.flight_list), leg_role(i, n), seed_of(conversation_id, seg.segment_id, seg.date))
             for i, seg in enumerate(payload.segments)]
    # 航班票价经常查不到（时刻表接口不给价）：fill_ledger 不记 0 元，不能拿 0 当真实价格
    ledger = fill_ledger(legs, [(_fmt_option(b), b.price) if b else None for b in picks])
    if len(ledger.selections) != len(legs):
        # 记一条
        app_logger.warning(f"⚠️ 自动模式航班代选不完整（{len(ledger.selections)}/{len(legs)} 段有候选），本轮不推进")
        return []
    await commit_legs(conversation_id, "flight", ledger)
    # 记一条
    app_logger.info(f"✅ 自动模式已代选 {len(legs)} 段航班（价格+飞行时间+出发时段），推进到住宿步")
    return ledger.texts

_LEG_UNAVAILABLE = "实时班次暂不可用（可现场购票/改期）"


async def apply_flight_selection(
    conversation_id: str, payload: FlightSubmitPayload
) -> FlightSubmitResult:
    """前端提交卡片：检查提交的内容，记下每段选了哪一班，进入住宿步（不检查航班时间）"""
    result = await validate_flight_submission(payload, cache_key=conversation_id)
    if not result.ok:
        return result
    agent, config, state = await get_agent_and_state(conversation_id)
    done = step_guard(state, FlightSubmitResult, payload, "航班")
    if done:
        return done
    legs = _legs_with_dates(state)
    entries = chosen_entries(legs, await get_cached_payload(conversation_id), payload,
                             lambda seg: seg.flight_list, _fmt_option, _LEG_UNAVAILABLE)
    ledger = fill_ledger(legs, entries)
    if not legs or len(ledger.selections) != len(legs):
        return FlightSubmitResult(
            ok=False, code="INCOMPLETE",
            # 提示语
            msg=f"提交的航班未能覆盖全部行程段（应 {len(legs)} 段，匹配 {len(ledger.selections)} 段），"
                f"请在卡片里重新选择后提交",
        )
    await commit_legs(conversation_id, "flight", ledger, (agent, config))
    app_logger.info(f"✅ 多段航班已提交并落库：{len(legs)} 段，推进到住宿步")
    return FlightSubmitResult(
        ok=True, code="OK",
        msg=f"已确认 {len(legs)} 段航班，继续为您规划住宿与行程",
        accepted=list(payload.segments),
        texts=ledger.texts,
    )


__all__ = [
    "flight_mode_requested",
    "flight_card_mode",
    "emit_flight_skill_ui",
    "auto_select_flights",
    "apply_flight_selection",
    "build_lead_text",
]
