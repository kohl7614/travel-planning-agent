"""多段高铁卡片的数据：同时查每一段的车次，拼成卡片要的数据；用户提交后核对选的对不对

  1. 数据是真的：直接用项目里已有的 12306 工具（get-tickets）查真实车次，不写假数据；
  2. 几段同时查（asyncio.gather），总共只等最慢的那一段；
  3. 这里只负责拼数据：拿原文 → parse_ticket_rows 解析 → 拼成 TrainMultiSegmentPayload；
  4. 不检查时间：不比较到站和发车的先后，不逐段确认，也不锁票；
  5. 提交时只核对 segment_id、option_id 在不在候选里（option_id = 车次-发车时刻-到达站，
     因为同一段里车次号可能重复），也不检查时间
"""
import asyncio
from typing import Any, Optional

from langchain_core.tools import BaseTool

from app.capabilities.base import PayloadCache
from app.capabilities.train_multi_segment.train_skill_schema import (
    TRAIN_MULTI_SEGMENT_SKILL,
    TrainLeg,
    TrainMultiSegmentPayload,
    TrainOption,
    TrainSegment,
    TrainSubmitPayload,
    TrainSubmitResult,
)
from app.tools.mcp_tools import get_all_mcp_tools
from app.tools.mcp_parsers import parse_ticket_rows
from app.utils.logger import app_logger

# 席别的优先顺序和 mcp_parsers._SEAT_ORDER 一样，保证取到的是同一档票价
_SEAT_PRIORITY = ("二等座", "硬座", "一等座", "硬卧", "软卧", "无座")

# 查询工具找一次就存起来，几段同时查时共用同一个工具
_QUERY_TOOL: Optional[BaseTool] = None

# 最近一次发给前端的候选：提交时就拿它来核对（前端显示的就是这一份）
# 按 cache_key 分开存（交通步传会话 id），几个会话同时用也不会互相覆盖。
# 以前是一个全局变量，几个人同时用时会互相覆盖，提交时核对到的是别人的候选
_PAYLOAD_CACHE: PayloadCache[TrainMultiSegmentPayload] = PayloadCache("train", model_cls=TrainMultiSegmentPayload)


# 取缓存的卡片，提交核对用
async def get_cached_payload(cache_key: Optional[str] = None) -> Optional[TrainMultiSegmentPayload]:
    """取这个会话最近一次发给前端的候选（提交时核对用），没有就返回 None"""
    return await _PAYLOAD_CACHE.get(cache_key)


def train_score(minutes: int, price: float) -> float:
    """给一趟车打分：历时（分钟）+ 票价/10（1 分钟大约算 0.1 元），越低越好

    状态机的自动代选（train_flow._pick_best）和快速通道（express._pick_train）都用这个函数，
    同一批候选两边挑出来的是同一趟车
    """
    return minutes + float(price) / 10


async def _resolve_query_tool() -> Optional[BaseTool]:
    """找到 12306 查车票的工具：看它的必填参数有没有 date、fromStation、toStation，不写死工具名

    要用 get_all_mcp_tools() 拿到的原始工具，因为这里要解析 12306 返回的完整原文
    """
    global _QUERY_TOOL
    if _QUERY_TOOL is not None:
        return _QUERY_TOOL
    # get-interline-tickets（中转票）的必填参数也正好是这三个（见 tests/fixtures/mcp_samples/_tools.json），
    # 只按参数认的话，哪个排在前面就用哪个；中转票的返回格式不一样，解析出来是 0 趟。所以先按名字找 get-tickets
    for item in sorted(await get_all_mcp_tools(), key=lambda t: getattr(t, "name", "") != "get-tickets"):
        schema = item.args_schema if isinstance(item.args_schema, dict) else {}
        # 按"必须有 date、fromStation、toStation 三个参数"来认 12306 的工具，不写死工具名
        if {"date", "fromStation", "toStation"} <= set(schema.get("required") or []):
            _QUERY_TOOL = item
            app_logger.info(f"🚄 train_multi_segment 复用 12306 工具：{item.name}")
            return _QUERY_TOOL
    # 没找到
    app_logger.warning("⚠️ train_multi_segment 未找到 12306 车票查询工具（date/fromStation/toStation）")
    return None


def _pick_seat(seats: dict, prefer: str) -> Optional[tuple[str, tuple[str, float]]]:
    """挑席别：先用用户想要的，没有就按 _SEAT_PRIORITY 的顺序找，再没有就用返回的第一个"""
    if prefer and prefer in seats:
        return prefer, seats[prefer]
    for name in _SEAT_PRIORITY:
        if name in seats:
            return name, seats[name]
    if seats:
        name = next(iter(seats))
        return name, seats[name]
    return None


def _ticket_status(raw_status: str) -> str:
    """统一余票状态的写法：有 → 有票，无 → 无票，候补照旧，纯数字 → N张（前端原样显示）"""
    text = (raw_status or "").strip()
    if text in ("有", "有票"):
        return "有票"
    if text in ("无", "无票", "--", "*", ""):
        return "无票" if text else "未知"
    if "候补" in text:
        return "候补"
    # 判断"整串都是数字"用 str.isdecimal() 就够了
    if text.isdecimal():
        return f"{text}张"
    return text


def ticket_available(raw_status: str) -> bool:
    """这个余票状态能不能买：有票、候补、N张、剩余N张算能买；无票、空的（不知道）和其他看不懂的都不算

    状态机自动代选和快速通道都用这一个判断。以前两边各写一套：快速通道不认纯数字的余票，
    状态机又把"不知道"和没见过的状态当成能买，同一份数据两边会挑出不同的车
    """
    s = _ticket_status(raw_status)
    return s in ("有票", "候补") or s.endswith("张") or s.startswith("剩余")

def option_id_of(row: dict) -> str:
    """一段里每一趟车的唯一标识：车次-发车时刻-到达站

    12306 的真实数据里车次号不唯一：同一段可能有同一个车次、到不同站的两趟
    （比如 G1308 08:36，一趟到"石家庄"、一趟到"正定机场"）。要是拿车次号当标识，
    前端会把两趟一起勾上，后端记的时候也只会取到第一趟（到达站、票价全错）。
    所以凡是要分清"哪一趟"的地方（选中、核对、记录）都用这个标识
    """
    return f"{row.get('code')}-{row.get('dep')}-{row.get('to')}"


def train_option_score(o: "TrainOption") -> float:
    """卡片上排候选用的分：历时 + 票价/10，买不到票的往后排"""
    from app.capabilities.base import duration_to_minutes
    # 买得到的加 0 分，买不到的排后面
    return train_score(duration_to_minutes(o.duration), float(o.price)) + (0 if ticket_available(o.ticketStatus) else 500)


def _rows_to_options(rows: list[dict], prefer_seat: str, limit: int) -> list[TrainOption]:
    """12306 原始数据 → TrainOption，取 limit 趟给卡片

    以前按发车时间取最前面 limit 趟，卡片上全是凌晨和早上的车。现在合理时间（06:00~22:00）、
    综合分低的优先，挑好再按发车时间排（见 capabilities/base/selection.py）
    """
    from app.capabilities.base.selection import shortlist
    options: list[TrainOption] = []
    for row in rows:
        picked = _pick_seat(row.get("seats") or {}, prefer_seat)
        if not picked:
            continue
        seat_name, (status, price) = picked
        options.append(TrainOption(
            trainNo=row["code"], startTime=row["dep"], endTime=row["arr"],
            startStation=row["from"], endStation=row["to"], duration=row["dur"],
            price=float(price), seatType=seat_name, ticketStatus=_ticket_status(status),
            option_id=option_id_of(row),
        ))
    return shortlist(options, lambda o: o.startTime, train_option_score, limit)


async def _query_one_leg(
    query_tool: BaseTool, segment_id: str, leg: TrainLeg, prefer_seat: str, limit: int
) -> TrainSegment:
    """查一段的车次（由 asyncio.gather 几段一起调）；出任何错都返回空的 train_list，不抛"""
    travel_date = (leg.travel_date or "").strip()
    try:
        raw = await query_tool.ainvoke({
            "date": travel_date, "fromStation": leg.from_, "toStation": leg.to,
        })
    except Exception as exc:
        # 记一条
        app_logger.warning(f"⚠️ train_multi_segment {segment_id}（{leg.from_}→{leg.to}）查询异常：{exc}")
        return TrainSegment(
            segment_id=segment_id, from_=leg.from_, to=leg.to,
            date=travel_date, train_list=[],
        )
    rows = parse_ticket_rows(raw)
    options = _rows_to_options(rows, prefer_seat, limit)
    app_logger.info(
        f"🚄 train_multi_segment {segment_id} {leg.from_}→{leg.to} {travel_date} "
        f"解析 {len(rows)} 趟 → 取 {len(options)} 趟"
    )
    return TrainSegment(
        segment_id=segment_id, from_=leg.from_, to=leg.to,
        date=travel_date, train_list=options,
    )


async def build_train_multi_segment_payload(
    legs: list[Any],
    seat_type: str = "二等座",
    max_options_per_leg: int = 10,
    cache_key: Optional[str] = None,
) -> TrainMultiSegmentPayload:
    """同时查全部段，拼成卡片要的数据，并存一份给提交时核对（不是工具，代码直接调）

    legs 有几段就查几段；日期是空的就原样空着让前端显示，不推算、不检查先后。
    cache_key 一般传会话 id，保证提交时核对的是这个会话自己的候选
    """
    try:
        # 统一成 TrainLeg
        parsed = [leg if isinstance(leg, TrainLeg) else TrainLeg.model_validate(leg) for leg in legs]
    except Exception as exc:
        app_logger.warning(f"⚠️ train_multi_segment 入参不合法，已降级为空 payload：{exc}")
        return TrainMultiSegmentPayload(segments=[])
    if not parsed:
        return TrainMultiSegmentPayload(segments=[])
    query_tool = await _resolve_query_tool()
    if query_tool is None:
        empty = TrainMultiSegmentPayload(segments=[
            TrainSegment(segment_id=f"s{i}", from_=leg.from_, to=leg.to,
                         date=(leg.travel_date or "").strip(), train_list=[])
            for i, leg in enumerate(parsed, 1)
        ])
        await _PAYLOAD_CACHE.store(empty, cache_key)
        return empty
    # 全部段同时查：总共只等最慢的那一段
    segments = await asyncio.gather(*[
        _query_one_leg(query_tool, f"s{index}", leg, seat_type, max_options_per_leg)
        for index, leg in enumerate(parsed, 1)
    ])
    payload = TrainMultiSegmentPayload(segments=list(segments))
    await _PAYLOAD_CACHE.store(payload, cache_key)
    return payload


# ==================== 提交：只检查选的是不是候选里的（不检查时间） ====================

async def validate_train_submission(
    payload: TrainSubmitPayload, cache_key: Optional[str] = None
) -> TrainSubmitResult:
    """核对提交的 segment_id 在不在、option_id 是不是这一段的候选；不比较任何时间"""
    cached = await get_cached_payload(cache_key)
    if cached is None:
        return TrainSubmitResult(
            ok=False, code="NO_PAYLOAD",
            msg="尚无候选班次记录，请先获取班次卡片后再提交",
        )
    items = payload.segments
    if not items:
        return TrainSubmitResult(
            ok=False, code="EMPTY_SELECTION", msg="提交内容为空，至少要选择一段车次",
        )
    # 核对用 option_id（同一段里车次号可能重复，不能当标识）：没有 option_id 一律拦下让用户重选，
    # 不拿车次号去凑，免得悄悄记错车
    no_id = [f"{item.segment_id}·{item.trainNo or '未填写车次号'}"
             for item in items if not (item.option_id or "").strip()]
    if no_id:
        return TrainSubmitResult(
            ok=False, code="MISSING_OPTION_ID",
            msg=f"以下选择缺少车次标识（option_id）：{'、'.join(no_id)}；"
                f"请在卡片中重新选择后提交",
        )
    by_id = {seg.segment_id: seg for seg in cached.segments}
    unknown = [item.segment_id for item in items if item.segment_id not in by_id]
    if unknown:
        return TrainSubmitResult(
            ok=False, code="SEGMENT_NOT_FOUND",
            msg=f"不存在的行程段：{'、'.join(unknown)}；合法段为 {'、'.join(by_id)}",
        )
    bad_train = [
        f"{item.segment_id}·{item.option_id}" for item in items
        if item.option_id not in {t.option_id for t in by_id[item.segment_id].train_list}
    ]
    if bad_train:
        return TrainSubmitResult(
            ok=False, code="TRAIN_NOT_FOUND",
            msg=f"以下车次不在该段候选列表中：{'、'.join(bad_train)}",
        )
    chosen = {item.segment_id for item in items}
    # 这一段查不到车（卡片上是灰的）不算漏选，不然这一段根本没得选，
    #   用户永远选不全，就卡在交通步了。只有"有车却没选"才算没选全
    missing = [seg.segment_id for seg in cached.segments
               if seg.segment_id not in chosen and seg.train_list]
    if missing:
        return TrainSubmitResult(
            ok=False, code="INCOMPLETE",
            msg=f"以下行程段尚未选择车次：{'、'.join(missing)}",
        )
    return TrainSubmitResult(
        ok=True, code="OK",
        msg=f"已收到 {len(items)} 段选中车次，基础合法性校验通过（未做任何时间校验）",
        accepted=items,
    )


__all__ = [
    "TRAIN_MULTI_SEGMENT_SKILL",
    "build_train_multi_segment_payload",
    "get_cached_payload",
    "train_score",
    "validate_train_submission",
]
