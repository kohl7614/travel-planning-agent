"""多段住宿卡片的数据：同时查每座城的酒店，拼成卡片要的数据；用户提交后核对选的对不对

和多段高铁一个思路：
  1. 数据是真的：用项目里已有的酒店 MCP 工具（searchHotels / find-hotels），不写假数据；
  2. 几段同时查（asyncio.gather），总共只等最慢的那一段；
  3. 每段单独解析、单独决定模式：同一张卡片里，第 1 座城可以是门店、第 2 座城可以是品牌；
  4. 候选编号在一段里唯一：{segment_id}-{序号}（h1-1、b2-3），几段之间不会撞号；
  5. 某段查失败或者解析不出门店，只有这一段改成给品牌，其他段照常，对话不会卡住；
  6. 提交时只核对：段在不在、模式对不对、编号是不是候选里的、每段都选了没有。不检查日期
"""
import asyncio
from typing import Any, Optional

from langchain_core.tools import BaseTool

# 怎么找工具、怎么拼参数、怎么解析、查不到时给什么品牌，都在同包的 hotel_parser.py 里（全项目只有一份）；
# 这里只管：几段同时查、给每段的候选编号、提交时核对
from app.capabilities.base import PayloadCache
from app.capabilities.hotel_multi_segment.hotel_parser import (
    brand_fallback,
    build_args,
    hotels_from_raw,
    resolve_hotel_tool,
    stay_nights,
)
from app.capabilities.hotel_multi_segment.hotel_skill_schema import (
    HOTEL_MULTI_SEGMENT_SKILL,
    HotelMultiSegmentItem,
    HotelMultiSegmentPayload,
    HotelMultiSegmentSubmitPayload,
    HotelMultiSegmentSubmitResult,
    HotelSegmentInput,
    HotelSubmitSelection,
)
from app.utils.logger import app_logger

# 最近一次发给前端的候选：提交时就拿它来核对（前端显示的就是这一份）
# 按 cache_key 分开存（一般传会话 id），几个会话同时用也不会互相覆盖
_PAYLOAD_CACHE: PayloadCache[HotelMultiSegmentPayload] = PayloadCache("hotel", model_cls=HotelMultiSegmentPayload)


# 取缓存的卡片，提交核对用
async def get_cached_payload(cache_key: Optional[str] = None) -> Optional[HotelMultiSegmentPayload]:
    """取这个会话最近一次发给前端的候选（提交时核对用），没有就返回 None"""
    return await _PAYLOAD_CACHE.get(cache_key)


# 价格低于这个数就当不真实：接口偶尔会返回"14元/晚"这种价格
_MIN_HOTEL_PRICE = 25.0


def hotel_rank(price: float, score: float) -> tuple:
    """给门店排序用的分数（越小越好，配合 min 挑一家）

    价格低得离谱的排最后；评分 4.5 以上的按价格从低到高；评分不到 4.5 的按评分从高到低，同分挑便宜的。
    状态机的自动代选（hotel_flow.auto_select_hotels）和快速通道（express._pick_hotel）都用这个函数，
    同一批候选两边挑出来的是同一家
    """
    if float(price) < _MIN_HOTEL_PRICE:
        return (2, float("inf"), 0.0)
    if float(score) >= 4.5:
        return (0, float(price), 0.0)
    return (1, -float(score), float(price))


def pick_best_hotel(options: list[Any]) -> Optional[Any]:
    """从门店里挑一家；全都是低得离谱的价格就返回 None（不硬挑，交给调用方老实说明）

    "低得离谱"的标准和 hotel_rank 用的是同一个数（_MIN_HOTEL_PRICE）
    """
    if not options:
        return None
    best = min(options, key=lambda o: hotel_rank(o.pricePerNight, o.starRating))
    return None if float(best.pricePerNight) < _MIN_HOTEL_PRICE else best


def _reid(segment_id: str, items: list[Any], field: str) -> list[Any]:
    """给候选重新编号，保证一段里唯一：h1-1、h1-2（门店）、b2-1（品牌）

    每段解析出来的编号都是 h1、h2、b1、b2，几段拼在一起就撞号了（第 2 段的 h1 和第 1 段的同名），
    所以改成 {segment_id}-{序号}，提交和核对都认这个编号
    """
    return [item.model_copy(update={field: f"{segment_id}-{index}"})
            for index, item in enumerate(items, 1)]


async def _query_one_segment(
    tool: Optional[BaseTool], segment_id: str, segment: HotelSegmentInput, limit: int
) -> HotelMultiSegmentItem:
    """查一段的住宿（由 asyncio.gather 几段一起调）

    出错了、或者解析不出门店，都只影响这一段：这一段改成给品牌，其他段照常返回
    """
    nights = stay_nights(segment.checkInDate, segment.checkOutDate)
    options: list[Any] = []
    if tool is not None:
        args = build_args(
            tool, segment.city, segment.checkInDate, nights,
            segment.guestCount, segment.priceLevel, limit,
        )
        try:
            raw = await tool.ainvoke(args)
            options = hotels_from_raw(raw, nights, limit)
        except Exception as exc:
            # 记一条，这一站走品牌候选
            app_logger.warning(f"⚠️ hotel_multi_segment {segment_id}（{segment.city}）查询失败，本段降级品牌模式：{exc}")
    base = {
        "segment_id": segment_id, "city": segment.city, "checkInDate": segment.checkInDate,
        "checkOutDate": segment.checkOutDate, "guestCount": segment.guestCount,
        "priceLevel": segment.priceLevel,
    }
    if options:
        return HotelMultiSegmentItem(
            # 门店模式，品牌列表是空的
            **base, mode="hotel", hotel_list=_reid(segment_id, options, "hotel_id"), brand_list=[],
        )
    # 情况 B：查不到实时报价 → mode="brand"（按档位给几个常见连锁品牌，不编门店和价格）
    return HotelMultiSegmentItem(
        **base, mode="brand", hotel_list=[],
        brand_list=_reid(segment_id, brand_fallback(segment.priceLevel), "brand_id"),
    )


async def build_hotel_multi_segment_payload(
    segments: list[Any],
    max_options_per_segment: int = 10,
    cache_key: Optional[str] = None,
) -> HotelMultiSegmentPayload:
    """同时查全部住宿段，拼成卡片要的数据，并存一份给提交时核对（不是工具，代码直接调）

    传进来几段就查几段；每段单独决定是门店还是品牌，可以混着来。
    cache_key 一般传会话 id，保证提交时核对的是这个会话自己的候选
    """
    try:
        # 统一成 HotelSegmentInput
        parsed = [seg if isinstance(seg, HotelSegmentInput) else HotelSegmentInput.model_validate(seg)
                  for seg in segments]
    except Exception as exc:
        app_logger.warning(f"⚠️ hotel_multi_segment 入参不合法，已降级为空 payload：{exc}")
        return HotelMultiSegmentPayload(segments=[])
    if not parsed:
        return HotelMultiSegmentPayload(segments=[])
    tool = await resolve_hotel_tool()
    items = await asyncio.gather(*[
        _query_one_segment(tool, f"h{index}", segment, max_options_per_segment)
        for index, segment in enumerate(parsed, 1)
    ])
    payload = HotelMultiSegmentPayload(segments=list(items))
    await _PAYLOAD_CACHE.store(payload, cache_key)
    app_logger.info(
        f"🏨 hotel_multi_segment 出参：{len(payload.segments)} 段 / "
        f"模式 {'、'.join(f'{s.segment_id}={s.mode}' for s in payload.segments)}"
    )
    return payload


# ==================== 提交：只检查选的是不是候选里的（不检查日期） ====================
def _selection_text(segment: HotelMultiSegmentItem, item: HotelSubmitSelection) -> str:
    """选中的那家写成一行给人看的文字（接口那边用它接着跑下一步）"""
    head = f"{segment.city}（{segment.checkInDate} 至 {segment.checkOutDate}）"
    if item.mode == "hotel":
        picked = next((h for h in segment.hotel_list if h.hotel_id == item.hotel_id), None)
        if picked:
            # 写酒店、每晚价格、总价
            return f"{head}：{picked.hotelName}，{picked.pricePerNight:g}元/晚，总价 {picked.totalPrice:g}元"
    picked = next((b for b in segment.brand_list if b.brand_id == item.brand_id), None)
    if picked:
        # 写品牌，说明实时报价不可用
        return f"{head}：{picked.brandName}（实时报价不可用，仅选定品牌，具体门店到店择优选同档位）"
    return head


def _selection_price(segment: HotelMultiSegmentItem, item: HotelSubmitSelection) -> float:
    """选中的那家每晚多少钱；品牌那种没有实时报价，返回 0 表示不算进预算

    和 _selection_text 读的是同一条候选，一个给人看，一个给代码算。
    与其让后面的代码从"358元/晚"这串字里抠出 358，不如在这里直接把数字给出去
    """
    if item.mode != "hotel":
        return 0.0
    picked = next((h for h in segment.hotel_list if h.hotel_id == item.hotel_id), None)
    return float(picked.pricePerNight) if picked else 0.0


async def validate_hotel_multi_submission(
    payload: HotelMultiSegmentSubmitPayload, cache_key: Optional[str] = None
) -> HotelMultiSegmentSubmitResult:
    """核对提交：段在不在、模式和发出去的一不一样、编号是不是这一段的候选、每段都选了没有"""
    cached = await get_cached_payload(cache_key)
    if cached is None:
        return HotelMultiSegmentSubmitResult(
            ok=False, code="NO_PAYLOAD",
            msg="后端尚无住宿候选记录，请先获取住宿卡片后再提交",
        )
    items = payload.segments
    if not items:
        return HotelMultiSegmentSubmitResult(
            ok=False, code="EMPTY_SELECTION", msg="提交内容为空，每段住宿都需要选择",
        )
    by_id = {seg.segment_id: seg for seg in cached.segments}
    unknown = [item.segment_id for item in items if item.segment_id not in by_id]
    if unknown:
        return HotelMultiSegmentSubmitResult(
            ok=False, code="SEGMENT_NOT_FOUND",
            msg=f"不存在的住宿段：{'、'.join(unknown)}；合法段为 {'、'.join(by_id)}",
        )
    for item in items:
        segment = by_id[item.segment_id]
        # 提交的模式（门店 / 品牌）要和发给前端的一样
        if item.mode != segment.mode:
            return HotelMultiSegmentSubmitResult(
                ok=False, code="MODE_MISMATCH",
                # 卡片是门店模式，提交的却是品牌，或者反过来
                msg=f"{item.segment_id} 段下发模式为 {segment.mode}，提交的却是 {item.mode}，请重新选择",
            )
        if item.mode == "hotel":
            if not item.hotel_id.strip():
                return HotelMultiSegmentSubmitResult(
                    ok=False,
                    code="MISSING_HOTEL_ID" if item.brand_id.strip() else "EMPTY_SELECTION",
                    msg=f"{item.segment_id} 段尚未选择酒店门店，请在卡片中选中一家后提交",
                )
            ids = {h.hotel_id for h in segment.hotel_list}
            if item.hotel_id not in ids:
                return HotelMultiSegmentSubmitResult(
                    ok=False, code="HOTEL_NOT_FOUND",
                    msg=f"{item.segment_id} 段的酒店 {item.hotel_id} 不在候选列表中"
                        f"（合法候选：{'、'.join(sorted(ids)) or '无'}）",
                )
        else:
            if not item.brand_id.strip():
                return HotelMultiSegmentSubmitResult(
                    ok=False,
                    code="MISSING_BRAND_ID" if item.hotel_id.strip() else "EMPTY_SELECTION",
                    # 提示语
                    msg=f"{item.segment_id} 段尚未选择酒店品牌，请在卡片中选中一个品牌后提交",
                )
            ids = {b.brand_id for b in segment.brand_list}
            if item.brand_id not in ids:
                return HotelMultiSegmentSubmitResult(
                    ok=False, code="BRAND_NOT_FOUND",
                    msg=f"{item.segment_id} 段的品牌 {item.brand_id} 不在候选列表中"
                        f"（合法候选：{'、'.join(sorted(ids)) or '无'}）",
                )
    chosen = {item.segment_id for item in items}
    missing = [seg.segment_id for seg in cached.segments if seg.segment_id not in chosen]
    if missing:
        return HotelMultiSegmentSubmitResult(
            ok=False, code="INCOMPLETE", msg=f"以下住宿段尚未选择：{'、'.join(missing)}",
        )
    by_item = {item.segment_id: item for item in items}
    # 走一遍就同时得到两样：给人看的文字，和每晚房价
    picked = {seg.city: _selection_price(seg, by_item[seg.segment_id]) for seg in cached.segments}
    return HotelMultiSegmentSubmitResult(
        ok=True, code="OK",
        msg=f"已收到 {len(items)} 段住宿选择，基础合法性校验通过（未做任何日期校验）",
        accepted=items,
        texts=[_selection_text(seg, by_item[seg.segment_id]) for seg in cached.segments],
        prices={city: price for city, price in picked.items() if price > 0},
    )


__all__ = [
    "HOTEL_MULTI_SEGMENT_SKILL",
    "build_hotel_multi_segment_payload",
    "get_cached_payload",
    "hotel_rank",
    "pick_best_hotel",
    "validate_hotel_multi_submission",
]
