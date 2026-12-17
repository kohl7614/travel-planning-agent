"""多段航班卡片的数据：同时查每一段的航班，拼成卡片要的数据；用户提交后核对选的对不对

和多段高铁一个思路：
  1. 数据是真的：用项目里已有的 VariFlight 航班工具（searchFlightsByDepArr），不写假数据；
  2. 几段同时查（asyncio.gather），总共只等最慢的那一段；
  3. 这里只负责拼数据：拿原文 → parse_flight_rows 解析 → 拼成 FlightMultiSegmentPayload；
  4. 不检查时间：不比较到达和起飞的先后，不逐段确认，也不锁票；
  5. 提交时只核对 segment_id、option_id 在不在候选里（option_id = 航班号-起飞时刻-到达机场）
"""
import asyncio
from typing import Any, Optional

from langchain_core.tools import BaseTool

from app.capabilities.base import PayloadCache
from app.capabilities.flight_multi_segment.flight_skill_schema import (
    FlightLeg,
    FlightMultiSegmentPayload,
    FlightOption,
    FlightSegment,
    FlightSubmitPayload,
    FlightSubmitResult,
)
from app.tools.mcp_parsers import (
    # _CITY_AIRPORT；_CITY_IATA
    _CITY_AIRPORT, _CITY_IATA, FLIGHT_PRICE_PARAMS, flight_price_args, parse_flight_prices, parse_flight_rows,
)
from app.tools.mcp_tools import get_flight_tools
from app.utils.logger import app_logger

# 查询工具找一次就存起来，几段同时查时共用同一个工具
_QUERY_TOOL: Optional[BaseTool] = None

# 最近一次发给前端的候选：提交时就拿它来核对（前端显示的就是这一份）
# 按 cache_key 分开存（交通步传的是会话 id），几个会话同时用也不会互相覆盖
_PAYLOAD_CACHE: PayloadCache[FlightMultiSegmentPayload] = PayloadCache("flight", model_cls=FlightMultiSegmentPayload)

# 查航班时刻的工具名
_FLIGHT_QUERY_TOOL_NAME = "searchflightsbydeparr"

# 票价工具：searchFlightsByDepArr 查的是航班时刻（时间、机型、准点率），一个票价字段都没有，
#   票价要问 getFlightPriceByCities（样本见 tests/fixtures/mcp_samples/）。以前还会去找 searchFlightItineraries，
#   它的参数和返回格式都不一样，解析不了，后来去掉了
_PRICE_TOOL_NAMES = ("getflightpricebycities",)
_PRICE_TOOL: Optional[BaseTool] = None
_PRICE_TOOL_RESOLVED = False


# 取缓存的卡片，提交核对用
async def get_cached_payload(cache_key: Optional[str] = None) -> Optional[FlightMultiSegmentPayload]:
    """取这个会话最近一次发给前端的候选（提交时核对用），没有就返回 None"""
    return await _PAYLOAD_CACHE.get(cache_key)


async def _resolve_query_tool() -> Optional[BaseTool]:
    """找到查航班时刻的工具 searchFlightsByDepArr，找不到返回 None（调用方把这段当空的）"""
    global _QUERY_TOOL
    if _QUERY_TOOL is not None:
        return _QUERY_TOOL
    for item in await get_flight_tools():
        if item.name.lower() == _FLIGHT_QUERY_TOOL_NAME:
            _QUERY_TOOL = item
            app_logger.info(f"✈️ flight_multi_segment 复用航班工具：{item.name}")
            return _QUERY_TOOL
    # 没找到
    app_logger.warning("⚠️ flight_multi_segment 未找到航班查询工具（searchFlightsByDepArr）")
    return None


async def _resolve_price_tool() -> Optional[BaseTool]:
    """找到查票价的工具，找不到返回 None（这段只是没价格，卡片照样显示时刻）"""
    global _PRICE_TOOL, _PRICE_TOOL_RESOLVED
    if _PRICE_TOOL_RESOLVED:
        return _PRICE_TOOL
    _PRICE_TOOL_RESOLVED = True
    tools = await get_flight_tools()
    for name in _PRICE_TOOL_NAMES:
        for item in tools:
            if item.name.lower() == name:
                _PRICE_TOOL = item
                app_logger.info(
                    f"💰 flight_multi_segment 票价工具：{item.name} "
                    f"（入参 schema：{_schema_props(item)}）"
                )
                return _PRICE_TOOL
    app_logger.warning(
        f"⚠️ flight_multi_segment 未找到票价工具（已试 {_PRICE_TOOL_NAMES}；"
        f"当前航班工具：{[t.name for t in tools]}），本次票价留空"
    )
    return None


def _schema_props(tool: BaseTool) -> list[str]:
    """取工具声明的参数名（MCP 工具的 args_schema 是一个 JSON Schema 字典）"""
    schema = tool.args_schema if isinstance(tool.args_schema, dict) else {}
    return list((schema.get("properties") or {}).keys())


async def _query_leg_prices(
    tool: Optional[BaseTool], segment_id: str, leg: "FlightLeg", travel_date: str
) -> tuple[dict[str, float], float]:
    """查一段航线的票价 → (按航班号的票价表, 这条航线的最低价)；出任何错都返回 ({}, 0.0)

    工具由调用方传进来：几段同时查时只找一次工具，大家共用；传 None 表示没有票价工具，这段就没价格
    """
    if tool is None:
        return {}, 0.0
    # 票价接口要的是城市码，时刻表要的是机场码，两张表别混了
    dep, arr = _CITY_IATA.get(leg.from_), _CITY_IATA.get(leg.to)
    if not dep or not arr:
        app_logger.warning(
            # 哪一段
            f"⚠️ flight_multi_segment {segment_id}（{leg.from_}→{leg.to}）无城市码，跳过票价查询"
        )
        return {}, 0.0
    args = flight_price_args(tool, travel_date, dep, arr)
    if args is None:
        app_logger.warning(
            # 提醒重新录样本
            f"⚠️ 票价工具 {tool.name} 的参数不是 {FLIGHT_PRICE_PARAMS}（声明的是 {_schema_props(tool)}），"
            # 提示语接上一行
            f"服务端可能改了接口：本段票价留空。重新录一次样本（tools/record_mcp_samples.py）再改"
        )
        return {}, 0.0
    try:
        raw = await tool.ainvoke(args)
    except Exception as exc:
        app_logger.warning(f"⚠️ flight_multi_segment {segment_id} 票价查询异常：{exc}")
        return {}, 0.0
    by_flight, lowest = parse_flight_prices(raw)
    app_logger.info(
        f"💰 flight_multi_segment {segment_id} {leg.from_}→{leg.to} 票价："
        f"{len(by_flight)} 班有价，航线最低 {lowest or '—'}"
    )
    return by_flight, lowest


def _duration(dep: str, arr: str) -> str:
    """按起飞和到达时刻算历时 HH:mm；跨天或者缺数据（到达早于起飞）就空着，不编"""
    try:
        dh, dm = (int(x) for x in dep.split(":"))
        ah, am = (int(x) for x in arr.split(":"))
    except Exception:
        return ""
    minutes = (ah * 60 + am) - (dh * 60 + dm)
    if minutes <= 0:
        return ""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def option_id_of(row: dict) -> str:
    """一段里每一班航班的唯一标识：航班号-起飞时刻-到达机场（光用航班号不够唯一）"""
    return f"{row.get('code')}-{row.get('dep')}-{row.get('to')}"


def flight_score(minutes: int, price: float) -> float:
    """给一班航班打分（越低越好）：飞行分钟 + 票价/10；票价不知道的按 3000 元算，排在有价格的后面

    状态机的卡片、自动代选和快速通道都用这个函数，口径和高铁的 train_score 一样（1 分 ≈ 1 分钟）
    """
    return float(minutes or 180) + (float(price) / 10 if float(price) > 0 else 300.0)


def flight_option_score(o: "FlightOption") -> float:
    """卡片上排候选、自动代选用的分：飞行分钟 + 票价/10，价格未知的排在有价格的后面"""
    from app.capabilities.base import duration_to_minutes
    return flight_score(duration_to_minutes(o.duration), float(o.price))


def _rows_to_options(
    rows: list[dict], limit: int, prices: Optional[dict[str, float]] = None
) -> list[FlightOption]:
    """航班原始数据 → FlightOption，取 limit 班给卡片

    价格只有一个来源：票价接口按航班号给的价格；没有就是 0，前端显示"价格待定"，不编。
    （时刻表接口不带票价，以前这里还先看"时刻表那一行自带的票价"，样本里一班都没有，删了）
    取哪几班和高铁一样：合理时间、综合分低的优先，再按起飞时间排（见 base/selection.py）
    """
    from app.capabilities.base.selection import shortlist
    table = prices or {}
    options = [FlightOption(
        flight_no=row.get("code") or "",
        dep_time=row.get("dep") or "",
        arr_time=row.get("arr") or "",
        dep_airport=row.get("from") or "",
        arr_airport=row.get("to") or "",
        price=float(table.get(str(row.get("code") or "").upper(), 0) or 0),
        duration=_duration(row.get("dep") or "", row.get("arr") or ""),
        option_id=option_id_of(row),
    ) for row in rows]
    return shortlist(options, lambda o: o.dep_time, flight_option_score, limit)


async def _query_one_leg(
    query_tool: BaseTool, price_tool: Optional[BaseTool],
    segment_id: str, leg: FlightLeg, limit: int
) -> FlightSegment:
    """查一段的航班（由 asyncio.gather 几段一起调）；出任何错都返回空的 flight_list，不抛"""
    travel_date = (leg.travel_date or "").strip()
    # 城市先换成机场码；没有机场码的城市不查、不猜
    dep, arr = _CITY_AIRPORT.get(leg.from_), _CITY_AIRPORT.get(leg.to)
    if not dep or not arr:
        app_logger.warning(
            # 哪一段没机场码
            f"⚠️ flight_multi_segment {segment_id}（{leg.from_}→{leg.to}）无机场码，跳过查询"
        )
        return FlightSegment(
            segment_id=segment_id, from_=leg.from_, to=leg.to,
            date=travel_date, flight_list=[],
        )
    # 时刻表和票价一起查（票价是另一个接口，一个查完再查另一个，每段要多等一倍时间）；
    #   return_exceptions=True：票价出错也不影响时刻表，卡片照样出，只是没价格
    schedule_raw, price_pair = await asyncio.gather(
        query_tool.ainvoke({"date": travel_date, "dep": dep, "arr": arr}),
        _query_leg_prices(price_tool, segment_id, leg, travel_date),
        return_exceptions=True,
    )
    if isinstance(schedule_raw, Exception):
        app_logger.warning(
            # 哪一段出错了
            f"⚠️ flight_multi_segment {segment_id}（{leg.from_}→{leg.to}）查询异常：{schedule_raw}"
        )
        return FlightSegment(
            segment_id=segment_id, from_=leg.from_, to=leg.to,
            date=travel_date, flight_list=[],
        )
    by_flight, lowest = ({}, 0.0) if isinstance(price_pair, Exception) else price_pair
    rows = parse_flight_rows(schedule_raw)
    options = _rows_to_options(rows, limit, by_flight)
    priced = sum(1 for o in options if o.price > 0)
    app_logger.info(
        f"✈️ flight_multi_segment {segment_id} {leg.from_}→{leg.to} {travel_date} "
        f"解析 {len(rows)} 班 → 取 {len(options)} 班（{priced} 班有票价）"
    )
    return FlightSegment(
        segment_id=segment_id, from_=leg.from_, to=leg.to,
        date=travel_date, flight_list=options,
        # 这一段的参考价：票价接口只给了"XX 元起"时放在这里，不能挨个填到每一班上（那就是编了）
        low_price=lowest,
    )


async def build_flight_multi_segment_payload(
    legs: list[Any],
    max_options_per_leg: int = 10,
    cache_key: Optional[str] = None,
) -> FlightMultiSegmentPayload:
    """同时查全部段，拼成卡片要的数据，并存一份给提交时核对（不是工具，代码直接调）

    legs 有几段就查几段；日期是空的就原样空着让前端显示，不推算、不检查先后。
    数据源用不了、解析出来是空的，就返回空的段，不抛异常打断对话。
    cache_key 一般传会话 id，保证提交时核对的是这个会话自己的候选
    """
    try:
        # 统一成 FlightLeg
        parsed = [leg if isinstance(leg, FlightLeg) else FlightLeg.model_validate(leg) for leg in legs]
    except Exception as exc:
        app_logger.warning(f"⚠️ flight_multi_segment 入参不合法，已降级为空 payload：{exc}")
        return FlightMultiSegmentPayload(segments=[])
    if not parsed:
        return FlightMultiSegmentPayload(segments=[])
    query_tool = await _resolve_query_tool()
    if query_tool is None:
        empty = FlightMultiSegmentPayload(segments=[
            FlightSegment(segment_id=f"s{i}", from_=leg.from_, to=leg.to,
                          date=(leg.travel_date or "").strip(), flight_list=[])
            for i, leg in enumerate(parsed, 1)
        ])
        await _PAYLOAD_CACHE.store(empty, cache_key)
        return empty
    price_tool = await _resolve_price_tool()
    segments = await asyncio.gather(*[
        _query_one_leg(query_tool, price_tool, f"s{index}", leg, max_options_per_leg)
        for index, leg in enumerate(parsed, 1)
    ])
    payload = FlightMultiSegmentPayload(segments=list(segments))
    await _PAYLOAD_CACHE.store(payload, cache_key)
    return payload


# ==================== 提交：只检查选的是不是候选里的（不检查时间） ====================
async def validate_flight_submission(
    payload: FlightSubmitPayload, cache_key: Optional[str] = None
) -> FlightSubmitResult:
    """核对提交的 segment_id 在不在、option_id 是不是这一段的候选；不比较任何时间"""
    cached = await get_cached_payload(cache_key)
    if cached is None:
        return FlightSubmitResult(
            ok=False, code="NO_PAYLOAD",
            msg="后端尚无候选航班记录，请先在交通步重新查询航班后再提交",
        )
    items = payload.segments
    if not items:
        return FlightSubmitResult(
            ok=False, code="EMPTY_SELECTION", msg="提交内容为空，至少要选择一段航班",
        )
    no_id = [f"{item.segment_id}·{item.flight_no or '未填写航班号'}"
             for item in items if not (item.option_id or "").strip()]
    if no_id:
        return FlightSubmitResult(
            ok=False, code="MISSING_OPTION_ID",
            msg=f"以下选择缺少航班标识（option_id）：{'、'.join(no_id)}；"
                f"请在卡片中重新选择后提交",
        )
    by_id = {seg.segment_id: seg for seg in cached.segments}
    unknown = [item.segment_id for item in items if item.segment_id not in by_id]
    if unknown:
        return FlightSubmitResult(
            ok=False, code="SEGMENT_NOT_FOUND",
            msg=f"不存在的行程段：{'、'.join(unknown)}；合法段为 {'、'.join(by_id)}",
        )
    bad_flight = [
        f"{item.segment_id}·{item.option_id}" for item in items
        if item.option_id not in {f.option_id for f in by_id[item.segment_id].flight_list}
    ]
    if bad_flight:
        return FlightSubmitResult(
            ok=False, code="FLIGHT_NOT_FOUND",
            msg=f"以下航班不在该段候选列表中：{'、'.join(bad_flight)}",
        )
    chosen = {item.segment_id for item in items}
    # 这一段查不到航班（卡片上是灰的）不算漏选，不然这一段根本没得选，
    #   用户永远选不全，就卡在交通步了。只有"有航班却没选"才算没选全
    missing = [seg.segment_id for seg in cached.segments
               if seg.segment_id not in chosen and seg.flight_list]
    if missing:
        return FlightSubmitResult(
            ok=False, code="INCOMPLETE",
            msg=f"以下行程段尚未选择航班：{'、'.join(missing)}",
        )
    return FlightSubmitResult(
        ok=True, code="OK",
        msg=f"已收到 {len(items)} 段选中航班，基础合法性校验通过（未做任何时间校验）",
        accepted=items,
    )

# ==================== 给 Agent 调用的两个工具 ====================


__all__ = [
    "build_flight_multi_segment_payload",
    "get_cached_payload",
    "validate_flight_submission",
]
