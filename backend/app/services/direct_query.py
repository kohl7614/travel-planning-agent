"""直查通道：用户单独问一趟车、一班飞机（"明天福州到深圳的高铁"）时，不进状态机，代码直接查 12306 或航班，拼成表格

缺出发地、目的地时最多追问两轮（问到的信息先存在 _PENDING_QUERY 里）
"""
import asyncio
import re
from datetime import date
from app.core.events import make_event, ROLE_ASSISTANT
from app.core.intent import detect_intent
from app.utils.logger import app_logger
from app.tools.mcp_parsers import _SEAT_ORDER as _TICKET_SEAT_ORDER
from app.core.intent import DAY_OFFSET as _DAY_OFFSET


# 车次表每段最多列几趟（表是代码拼的，不经过模型）
_TICKET_SEG_LIMIT = 10


# 高铁、动车的车次开头字母（G 高铁 / C 城际 / D 动车），用来把混进来的普速车剔掉
_HS_PREFIX = ("G", "C", "D")


def _row_seat_label(row: dict) -> str:
    """一趟车的票价文字：从各席别里按常用程度挑一个"""
    seats = row.get("seats") or {}
    for k in _TICKET_SEAT_ORDER:
        if k in seats:
            status, price = seats[k]
            return f"{k} {status} {price:g}元"
    return "票价未返回"


def _rows_to_seg(rows: list, seg: dict | None = None) -> dict:
    """把一次查询的车次整理成 {车次: (发车, 车次, 到达, 历时, 票价文字)}

    同一个车次只留发车最早的那条；传了 seg 的话，按同样的规则合并进去
    """
    seg = {} if seg is None else seg
    for r in rows:
        prev = seg.get(r["code"])
        # 同一个车次只留发车最早的那条（直查和交通步用的是同一个去重办法）
        if prev and prev[0] <= r["dep"]:
            continue
        seg[r["code"]] = (r["dep"], r["code"], r["arr"], r["dur"], _row_seat_label(r))
    return seg


def _hs_only(seg: dict) -> dict:
    """这一段里有 G/C/D 开头的车，就把混进来的普速（K/T/Z/纯数字）剔掉；整段只有普速就原样保留"""
    if any(v[1][:1] in _HS_PREFIX for v in seg.values()):
        return {k: v for k, v in seg.items() if v[1][:1] in _HS_PREFIX}
    return seg


def _render_ticket_table(segs: dict, header: str, tail: str) -> str:
    """把"每段 → 车次"拼成 Markdown 表格（先剔掉混进来的普速）；没数据返回空字符串"""
    segs = {k: _hs_only(v) for k, v in segs.items()}
    if not segs:
        return ""
    lines = ["\n\n---\n", header]
    total = 0
    for (frm, to), seg in segs.items():
        items = sorted(seg.values())[:_TICKET_SEG_LIMIT]
        lines.append(f"\n### {frm} → {to}\n\n")
        lines.append("| 车次 | 出发→到达 | 历时 | 票价 |\n|---|---|---|---|\n")
        for dep, code, arr, dur, seat in items:
            lines.append(f"| {code} | {dep}→{arr} | {dur} | {seat} |\n")
        total += len(items)
    lines.append(tail)
    # 记一条
    app_logger.info(f"✅ 直出真实班次清单：{len(segs)} 段 / {total} 趟（表外车次均视为编造）")
    return "".join(lines)


_FLIGHT_LIMIT = 10


def _render_flight_table(rows: list[dict]) -> str:
    """把航班拼成表格：只放真正解析出来的航班，不让模型编"""
    if not rows:
        return ""
    lines = [
        "\n\n---\n",
        "**以下为系统直出的实时航班（每班以本表为准，表外航班为无效信息）**\n", "\n",
        "| 航班 | 出发→到达 | 航司 | 准点率 | 航站楼 | 价格 |\n|---|---|---|---|---|---|\n"
    ]
    for r in rows[:_FLIGHT_LIMIT]:
        stop = f"（经停{r['stop']}）" if r.get("stop") else ""
        # 只用按航班号对上的真实票价，对不上就显示占位符
        price = f"{r['price']:.0f}元" if r.get("price") else "—"
        lines.append(
            f"| {r['code']}{stop} | {r['dep']}→{r['arr']} | {r['airline'][:8]} | "
            f"{r['ontime'] or '—'} | {r['terminal'] or '—'} | {price} |\n"
        )
    lines.append("\n以上为实时航班时刻，票价与余座以航空公司官方渠道为准。\n")
    app_logger.info(f"✅ 直出真实航班清单：{len(rows)} 班（表外航班均视为编造）")
    return "".join(lines)


async def _flight_table(frm: str, to: str, day: str) -> str:
    """航班直查：城市 → 机场码 → 调 VariFlight 工具 → 代码拼表格。没数据返回空字符串，不编航班"""
    # 放函数里 import
    from app.tools.mcp_parsers import _CITY_AIRPORT, _CITY_IATA, flight_price_args, parse_flight_prices, parse_flight_rows
    from app.tools.mcp_tools import get_flight_tools
    # 时刻表用机场码，票价接口用城市码，两套码不能混着用
    dep, arr = _CITY_AIRPORT.get(frm), _CITY_AIRPORT.get(to)
    if not dep or not arr:
        return ""

    tools = await get_flight_tools()
    tool = next((t for t in tools if t.name.lower() == "searchflightsbydeparr"), None)
    if tool is None:
        return ""

    ptool = next((t for t in tools if t.name.lower() == "getflightpricebycities"), None)
    cdep, carr = _CITY_IATA.get(frm), _CITY_IATA.get(to)

    async def _prices() -> str:
        """单独查票价；票价查失败只是价格那一列空着，航班照样显示"""
        if ptool is None or not (cdep and carr):
            # 记一条
            app_logger.info(f"[直查] 航班票价跳过：ptool={bool(ptool)} 城市码={cdep}/{carr}")
            return ""
        try:
            args = flight_price_args(ptool, day, cdep, carr)
            if args is None:
                # 记一条
                app_logger.warning(f"[直查] 票价工具参数和录的样本对不上（{ptool.name}），本次价格留空")
                return ""
            return await ptool.ainvoke(args)
        except Exception:
            app_logger.warning("[直查] 航班票价查询失败，本次表内价格留空", exc_info=True)
            return ""

    try:
        raw, price_raw = await asyncio.gather(
            tool.ainvoke({"date": day, "dep": dep, "arr": arr}), _prices())
    except Exception:
        app_logger.warning("[直查] 航班查询失败", exc_info=True)
        return ""

    rows = parse_flight_rows(raw)
    # 按航班号对票价；整条航线的最低价不能当成某一班的价格
    by_flight = parse_flight_prices(price_raw)[0] if price_raw else {}
    for r in rows:
        # 时刻表不带票价，价格只看票价接口；对不上的班次记 0，表里显示"价格待定"
        r["price"] = float(by_flight.get(str(r.get("code", "")).upper()) or 0)
    return _render_flight_table(rows) if rows else ""


# 直查时缺出发地、目的地或日期：先记下已经问到的，最多再追问 _PENDING_TTL 轮，过了就不管了
_PENDING_QUERY: dict[str, dict] = {}


_PENDING_TTL = 2


# 这条记录只有同一个会话下次发消息时才会清掉，用户问一半就走的会一直留在内存里，所以给个总数上限
_PENDING_MAX = 1000


def _cities_in(text: str) -> list[str]:
    """按在原文里出现的顺序，取出文字里提到的城市名"""
    try:
        from app.data.cities import CITY_PROVINCE
        return sorted({n for n in CITY_PROVINCE if n in text}, key=text.index)
    except Exception:
        return []


_MONTH_DAY_RE = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]")


def _fill_slots(slot: dict, text: str, intent) -> None:
    """把这次问到的信息填进去；已经有的不覆盖，一次给全了出发地和目的地就直接覆盖"""
    pair = _parse_city_pair(text)
    if pair:
        slot["frm"], slot["to"] = pair
    else:
        cities = _cities_in(text)
        if cities:
            city = cities[0]
            if "出发" in text or f"从{city}" in text:
                slot["frm"] = city
            elif not slot.get("to"):
                slot["to"] = city
            elif not slot.get("frm"):
                slot["frm"] = city
    if intent.date_word or _MONTH_DAY_RE.search(text) or _FULL_DATE_RE.search(text):
        slot["date"] = _parse_query_date(text)
    if intent.flight_object:
        slot["kind"] = "flight"
    elif intent.train_object:
        slot["kind"] = "train"


def _missing_slot_text(slot: dict) -> str:
    """按还缺什么，返回一句固定的追问（不调模型）"""
    kind = "航班" if slot.get("kind") == "flight" else "班次"
    frm, to = slot.get("frm"), slot.get("to")
    if frm and not to:
        # 问到达地
        return f"好的，从 **{frm}** 出发。您要到哪个城市？告诉我目的地（和日期）我就直接查{kind}。"
    if to and not frm:
        # 问出发地
        return f"好的，到 **{to}**。您从哪个城市出发？告诉我出发地（和日期）我就直接查{kind}。"
    return (f"您是想查{kind}吗？只要给我**出发地、到达地和日期**就行，"
            f"例如：「查明天福州到深圳的高铁」。")


def _parse_city_pair(text: str) -> tuple[str, str] | None:
    """认出发地和目的地：先在城市库里找，不够再用正则找"X到Y"
    """
    names = _cities_in(text)
    if len(names) >= 2:
        return names[0], names[1]
    # 认不出就退回宽松的正则
    m = re.search(r"([\u4e00-\u9fa5]{2,4})\s*(?:到|去|往|至|→)\s*([\u4e00-\u9fa5]{2,4})", text)
    return (m.group(1), m.group(2)) if m else None


def _parse_query_date(text: str) -> str:
    """认查询日期：完整日期 > 月日 > 明天后天这种词，都没有就用今天"""
    from datetime import date as _date, timedelta as _td
    today = _date.today()
    # 先认带年份的完整日期。以前没这一步，"2026-11-20" 会被下面那个月日的正则截成 "26-11"，
    # 月份不对就跳过了，最后悄悄按今天去查，用户拿到的是今天的班次
    m = _FULL_DATE_RE.search(text)
    if m:
        try:
            return _date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text) or re.search(
        r"(\d{1,2})\s*[-/]\s*(\d{1,2})", text
    )
    if m:
        try:
            picked = _date(today.year, int(m.group(1)), int(m.group(2)))
            # 只说了月日、今年的这一天又已经过了，用户说的多半是明年。不往后推一年的话会拼出一个过去的日期，
            # 查票时会被拒掉，最后提示成"没有余票"，很误导人
            if picked < today:
                picked = picked.replace(year=today.year + 1)
            return picked.isoformat()
        except ValueError:
            pass
    for word, off in _DAY_OFFSET:
        if word in text:
            return (today + _td(days=off)).isoformat()
    return today.isoformat()


async def try_direct_ticket_query(content: str, stream=None,
                                  conversation_id: str = "") -> str | None:
    """像是单独问一趟车、一班飞机的，就直接查好、拼成表格返回

    四个条件都满足才走：1. 提到了车票或航班，还有查询的动词或日期词；2. 没有规划行程的词；
    3. 认得出出发地和目的地；4. 对应的工具已经加载了。有一条不满足就返回 None，交给原来的流程
    """
    intent = detect_intent(content)
    slot = _PENDING_QUERY.get(conversation_id or "")

    # 还在等用户补充信息，但用户这句话说的是规划行程的事，就不查了，清掉
    if slot and intent.planning_noise:
        _PENDING_QUERY.pop(conversation_id or "", None)
        slot = None

    if not slot and not intent.looks_like_query:
        app_logger.info(f"[direct] 门禁①②未命中，交回原通道：{content[:30]}")
        return None

    slot = slot or {"kind": "flight" if intent.flight_object else "train"}
    _fill_slots(slot, content, intent)

    # 出发地或目的地还没有：接着追问；问的轮数超了就不走直查了
    if not (slot.get("frm") and slot.get("to")):
        slot["turns"] = slot.get("turns", 0) + 1
        if conversation_id and slot["turns"] <= _PENDING_TTL:
            # 满了，而且是新会话
            if conversation_id not in _PENDING_QUERY and len(_PENDING_QUERY) >= _PENDING_MAX:
                _PENDING_QUERY.pop(next(iter(_PENDING_QUERY)))
            _PENDING_QUERY[conversation_id] = slot
            app_logger.info(f"[direct] 槽位待补（第 {slot['turns']} 轮）：{slot}")
        else:
            _PENDING_QUERY.pop(conversation_id or "", None)
            return None
        text = _missing_slot_text(slot)
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, text))
        return text

    # 需要的信息都齐了，清掉这条待查记录
    _PENDING_QUERY.pop(conversation_id or "", None)
    frm, to, day = slot["frm"], slot["to"], slot.get("date") or _parse_query_date(content)

    def _emit(text: str) -> str:
        """往前端推事件都走这里，每个出口都调它，免得哪个分支漏推"""
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, text))
        return text

    # 带年份的完整日期可能已经过去了（只说月日的会自动推到明年）。这里要先拦住，
    # 不然 12306 拒掉以后，用户看到的是"没有查到可用班次"，以为是没票
    if day < date.today().isoformat():
        # 过去的日期查不了，直接告诉用户
        return _emit(f"**{day}** 已经过去了，只能查今天及以后的{'航班' if intent.flight_object else '班次'}，换个日期再问我就行。")

    _note = ""
    # 查航班；没有直飞的话自动改查同一天的高铁
    if intent.flight_object:
        if stream is not None:
            # 先推一句等待提示
            stream.push(make_event(ROLE_ASSISTANT, f"✈️ 正在为您查询 {frm} → {to} 的航班，请稍候…\n"))
        _ftable = await _flight_table(frm, to, day)
        if _ftable:
            # 记一条
            app_logger.info(f"✅ 直查通道（航班）：{day} {frm}→{to}（代码渲染，未走状态机）")
            return _emit(f"为您查询到 **{day}** {frm} → {to} 的航班：{_ftable}")
        # 没查到，先说一声
        _note = (f"未查询到 **{day}** {frm} → {to} 的直飞航班（航班数据源该航线暂无直飞班次），"
                 "为您附上同期高铁班次供参考：\n\n")

    # 查高铁
    try:
        from app.tools.mcp_tools import get_train_tools
        from app.tools.mcp_parsers import parse_ticket_rows
        tools = await get_train_tools()
    except Exception as exc:
        # 记一条
        app_logger.warning(f"[直查] 12306 工具获取失败，本次不走直查：{type(exc).__name__}: {exc}")
        return None

    tool = next((t for t in tools if t.name.lower() == "get-tickets"), None)
    if tool is None:
        return None

    if stream is not None:
        # 先推一句等待提示
        stream.push(make_event(ROLE_ASSISTANT, f"🚄 正在为您查询 {frm} → {to} 的高铁班次，请稍候…\n"))
    try:
        raw = await tool.ainvoke({"date": day, "fromStation": frm, "toStation": to})
    except Exception:
        app_logger.warning("[直查] 12306 班次查询失败", exc_info=True)
        # 照实告诉用户
        return _emit(_note + f"抱歉，**{day} {frm} → {to}** 的实时班次查询失败，请稍后重试或换一站查询。")

    rows = parse_ticket_rows(raw)
    if not rows:
        # 照实告诉用户，不编
        return _emit(_note + f"没有查到 **{day} {frm} → {to}** 的可用班次（12306 未返回余票数据），"
                             "您可以换一个日期或邻近车站再试。")

    table = _render_ticket_table(
        {(rows[0]["from"], rows[0]["to"]): _rows_to_seg(rows)},
        header="**以下为 12306 实时班次（数据来源：12306，余票与票价随时变动）**\n",
        tail="\n以上为查询结果，如需预订请在 12306 官方渠道下单。\n",
    )
    if not table:
        return None

    # 记一条
    app_logger.info(f"✅ 直查通道：{day} {frm}→{to} 共 {len(rows)} 趟（代码渲染，未走状态机）")
    return _emit(_note + f"为您查询到 **{day}** {frm} → {to} 的班次：{table}")


def _query_fallback_text(content: str, intent) -> str:
    """闲聊里看出用户想查交通、但信息不全（缺日期、缺出发地或目的地）时，回的一句固定的话

    不调模型、不编数据，只问用户还缺什么，不去查
    """
    kind = "航班" if (intent.flight_object and not intent.train_object) else "班次"
    pair = _parse_city_pair(content)
    if pair:
        frm, to = pair
        # 城市对认出来了，只是少了日期：问用户哪天走
        return (f"您是想查 **{frm} → {to}** 的{kind}吗？"
                f"告诉我日期我就直接给您真实数据，例如「明天」或「10月1日」。")
    return (f"您是想查{kind}吗？我可以直接查 12306 的实时班次与航班时刻，"
            f"只要给我**出发地、到达地和日期**就行，例如：「查明天福州到深圳的高铁」。")


# 带年份的完整日期：2026-11-20 / 2026/11/20 / 2026.11.20 / 2026年11月20日
_FULL_DATE_RE = re.compile(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")
