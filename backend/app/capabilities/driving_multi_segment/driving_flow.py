"""多段自驾卡片：交通步选自驾时，由这里接上状态机

和多段航班（flight_flow）一样，只是数据换成了高德驾车路线，而且用户只需要确认：
  1. emit_driving_skill_ui    手动模式：同时查全部段，把卡片推给前端
  2. auto_select_driving      自动模式：不用选，路线都查到了就直接记下来，进入住宿步
  3. apply_driving_selection  前端提交卡片：检查提交的内容，记下每段路线，进入住宿步（不检查时间和路线）

顺序是 高铁 > 航班 > 自驾：勾了好几种时，排在前面的那种接手，这里的 driving_card_mode 返回 False。
和航班、高铁唯一的区别：每段只给一条高德默认的路线，用户不能挑，只能整批确认
"""
from typing import Any, Optional

# 公共基座：缓存、取状态、算段号
from app.capabilities.base import SignatureCache, get_agent_and_state, leg_signature, legs_with_dates
from app.capabilities.base.transport import (
    cached_payload, commit_legs, fill_ledger, mode_requested, push_card, step_guard,
)
from app.capabilities.driving_multi_segment.driving_agent_tool import (
    build_driving_multi_segment_payload,
    _PAYLOAD_CACHE,
    get_cached_payload,
    validate_driving_submission,
)
from app.capabilities.driving_multi_segment.driving_skill_schema import (
    DRIVING_MULTI_SEGMENT_SKILL,
    DrivingLeg,
    DrivingMultiSegmentPayload,
    DrivingSegment,
    DrivingSubmitPayload,
    DrivingSubmitResult,
)
from app.utils.logger import app_logger

# 表单里的交通方式可能是中文，也可能是模型转成的英文，两种都认
_DRIVING_WORDS = {"driving", "自驾", "开车", "驾车", "自驾/开车"}


def driving_mode_requested(state: dict) -> bool:
    """表单勾了自驾，或者已经选定了自驾"""
    return mode_requested(state, "driving", _DRIVING_WORDS)


def _legs_with_dates(state: dict) -> list[DrivingLeg]:
    """每一段和这一段哪天走（日期怎么算见 base.legs_with_dates，这里只是包成 DrivingLeg）

    自驾不看发车时刻，日期只是显示用；算不出来就空着
    """
    # 每段一个 DrivingLeg
    return [DrivingLeg(from_=frm, to=to, travel_date=day) for frm, to, day in legs_with_dates(state)]


def driving_card_mode(state: dict) -> bool:
    """要不要发自驾卡片：选了自驾、高铁和航班都没选（自驾排最后），而且至少有一段交通"""
    from app.capabilities.flight_multi_segment.flight_flow import flight_mode_requested
    from app.capabilities.train_multi_segment.train_flow import train_mode_requested
    return (
        driving_mode_requested(state)
        and not train_mode_requested(state)
        and not flight_mode_requested(state)
        and len(_legs_with_dates(state)) >= 1
    )


def _fmt_route(seg: DrivingSegment) -> str:
    """把一段路线写成一行文字（没有车次号，就写"自驾 距离 耗时"），行程步直接拿来用"""
    dist = f"{seg.distance_km:g}km" if seg.distance_km > 0 else "距离未知"
    dur = seg.duration_text or "耗时未知"
    return f"自驾 {dist} {dur}"


async def emit_driving_skill_ui(
    stream: Any, conversation_id: str, state: dict
) -> tuple[Optional[DrivingMultiSegmentPayload], str]:
    """手动模式：同时查全部段，把卡片推给前端

    返回 (payload, status)，调用方按 status 决定回复写什么：
      pushed    已经推了卡片
      empty     每段都没查到路线，没推卡片（要老实告诉用户）
      skipped   这次不走自驾卡片（没选自驾 / 选了高铁或航班 / 0 段）
    """
    if not driving_card_mode(state):
        return None, "skipped"
    legs = _legs_with_dates(state)
    payload = await _payload_for(conversation_id, legs)
    if not any(seg.ok for seg in payload.segments):
        # 记一条
        app_logger.warning("⚠️ 交通步多段自驾路线全部为空，本次不下发确认卡片（避免空卡片）")
        return None, "empty"
    push_card(stream, DRIVING_MULTI_SEGMENT_SKILL, payload,
              # 日志文字
              f"🚗 已下发多段自驾确认卡片：{len(payload.segments)} 段（各段 ok={[s.ok for s in payload.segments]}）")
    return payload, "pushed"


def build_lead_text(payload: Optional[DrivingMultiSegmentPayload]) -> str:
    """卡片上面那句提示，固定的话，不让模型自己写"""
    n = len(payload.segments) if payload else 0
    return (f"已为您**并行查询**到全部 {n} 段自驾路线（每段均为高德默认策略的最优路线，"
            f"不可选策略）。请在下方卡片中逐段核对，确认无误后一次提交。\n")


# 同一个会话、同一批段，后面几轮直接用查过的结果，不再重复查高德
_SIG_CACHE: SignatureCache[DrivingMultiSegmentPayload] = SignatureCache("driving", model_cls=DrivingMultiSegmentPayload)


def _any_ok(payload: DrivingMultiSegmentPayload) -> bool:
    """每一段都查到路线才缓存（有一段临时失败就不缓存，下一轮重查这一批）

    以前"有一段查到就缓存"，失败的那段被一起缓存，这个会话里再也不重查
    """
    return all(seg.ok for seg in payload.segments)


async def _payload_for(
    conversation_id: str, legs: list[DrivingLeg]
) -> DrivingMultiSegmentPayload:
    """同一会话同一批段只查一次；每段都失败就不缓存，下一轮再查"""
    return await cached_payload(
        _SIG_CACHE, _PAYLOAD_CACHE, conversation_id, leg_signature(legs),
        # 没命中就真的去查
        lambda: build_driving_multi_segment_payload(legs, cache_key=conversation_id), _any_ok,
    )

async def auto_select_driving(conversation_id: str, state: dict) -> list[str]:
    """自动模式：不用选，路线都查到了就直接记下来，进入住宿步

    返回每段的文字；返回空列表表示没查全、没往下走
    """
    legs = _legs_with_dates(state)
    if not legs:
        return []
    payload = await _payload_for(conversation_id, legs)
    # 自驾不用选：每段都查到路线才往下走，有一段没查到就不走（交给调用方老实说明）
    ledger = fill_ledger(legs, [(_fmt_route(seg), 0) if seg.ok else None for seg in payload.segments])
    if len(ledger.selections) != len(legs):
        # 记一条
        app_logger.warning(f"⚠️ 自动模式自驾路线不完整（{len(ledger.selections)}/{len(legs)} 段可查），本轮不推进")
        return []
    # 自驾没有票价，写进去的 leg_prices 是空字典：从高铁、航班改成自驾时，上一次的票价就清掉了
    await commit_legs(conversation_id, "driving", ledger)
    app_logger.info(f"✅ 自动模式已确认 {len(legs)} 段自驾路线（默认策略），推进到住宿步")
    return ledger.texts


# 以前抄了高铁那句"可现场购票/改期"，放在自驾上说不通
_LEG_UNAVAILABLE = "实时路线暂不可用（出发前可在导航里重新规划）"


async def apply_driving_selection(
        conversation_id: str, payload: DrivingSubmitPayload
) -> DrivingSubmitResult:
    """前端提交卡片：记下每段路线，进入住宿步（只是确认，不做别的检查）"""
    result = await validate_driving_submission(payload, cache_key=conversation_id)
    if not result.ok:
        return result
    agent, config, state = await get_agent_and_state(conversation_id)
    done = step_guard(state, DrivingSubmitResult, payload, "自驾路线")
    if done:
        return done
    legs = _legs_with_dates(state)
    cached = await get_cached_payload(conversation_id)
    by_id = {seg.segment_id: seg for seg in (cached.segments if cached else [])}
    # 自驾只是确认，没有 option_id：查到路线的段照实记下，没查到的（卡片上是灰的）先占个位
    segs = [by_id.get(f"s{index + 1}") for index in range(len(legs))]
    # 整理成三份记录；过路费恒为 0，所以价格都是 0
    ledger = fill_ledger(legs, [None if seg is None else (_fmt_route(seg) if seg.ok else _LEG_UNAVAILABLE, 0)
                                for seg in segs])
    if not legs or len(ledger.selections) != len(legs):
        return DrivingSubmitResult(
            ok=False, code="INCOMPLETE",
            # 提示语
            msg=f"提交的自驾路线未能覆盖全部行程段（应 {len(legs)} 段，可确认 {len(ledger.selections)} 段），"
                f"请稍后在卡片里重新确认后提交",
        )
    await commit_legs(conversation_id, "driving", ledger, (agent, config))
    app_logger.info(f"✅ 多段自驾已提交并落库：{len(legs)} 段，推进到住宿步")
    return DrivingSubmitResult(
        ok=True, code="OK",
        msg=f"已确认 {len(legs)} 段自驾路线，继续为您规划住宿与行程",
        accepted=list(payload.segments),
        texts=ledger.texts,
    )


__all__ = [
    "driving_mode_requested",
    "driving_card_mode",
    "emit_driving_skill_ui",
    "auto_select_driving",
    "apply_driving_selection",
    "build_lead_text",
]
