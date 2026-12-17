"""用代码把行程和预算表拼成文字，再把整段文字分小段发给前端

模型只交结构化的逐日安排（submit_itinerary_body_tool），正文和预算表里的每个数字都是这里用代码拼出来的
"""
import re
import asyncio
from app.core.events import make_event, ROLE_ASSISTANT
from app.core.event_stream import EventStream
from app.config import settings
from app.utils.logger import app_logger


# 四个时段的英文键和中文名
_SLOT_RENDER = (("morning", "上午"), ("noon", "中午"), ("afternoon", "下午"), ("evening", "晚上"))


_INVITE_TAIL = "\n\n如需调整（天数/预算/目的地等），直接告诉我即可。"


def _render_confirmed_block(transport_legs: list | None, hotels: list | None) -> str:
    """"已确认的交通与住宿"那一块（内容来自状态里的 selected_transport_legs / selected_hotels）

    两样都是空的就整块不写：本地游玩没有交通、或者酒店没选上时，不硬凑
    """
    legs = [str(x).strip() for x in (transport_legs or []) if str(x).strip()]
    stays = [str(x).strip() for x in (hotels or []) if str(x).strip()]
    if not legs and not stays:
        return ""
    out = ["### 已确认的交通与住宿\n"]
    if legs:
        out.append("\n- **交通**\n")
        out.extend(f"  - {t}\n" for t in legs)
    if stays:
        out.append("\n- **住宿**\n")
        out.extend(f"  - {h}\n" for h in stays)
    return "".join(out)


def _render_itinerary_body(
    days: list, budget: dict, req: dict,
    transport_legs: list | None = None, hotels: list | None = None,
    leg_prices: dict | None = None,
) -> str:
    """逐日行程 → 正文 + 预算表（全是代码拼的，数字不来自模型）

    transport_legs / hotels：状态里已经选好的交通和住宿（selected_transport_legs / selected_hotels）。
    leg_prices：每段的票价，决定交通费那一项写"各段票价"还是"估算"；不传就按原来的写法
    """
    if not days:
        return ""
    confirmed = _render_confirmed_block(transport_legs, hotels)
    lines = [confirmed + "\n", "### 详细行程\n"] if confirmed else ["### 详细行程\n"]

    for d in days:
        city = str(d.get("city") or "").strip()
        # 交通日的标题写成"上海→天津"（取代码写的班次条目里的起止城市，见 itinerary_tools._leg_item）：
        # 那天出发前还在上海，只写"天津"会让人以为一整天都在天津
        route = re.search(r"乘「\S+ (\S+?)→(\S+?)」", " ".join(str(x) for k, _ in _SLOT_RENDER for x in (d.get(k) or [])))
        city = f"{route.group(1)}→{route.group(2)}" if route else city
        lines.append(f"\n#### Day {d.get('day')}{' ' + city if city else ''}\n")
        for key, label in _SLOT_RENDER:
            items = [str(x).strip() for x in (d.get(key) or []) if str(x).strip()]
            if not items:
                continue
            lines.append(f"\n- **{label}**\n")
            lines.extend(f"  - {it}\n" for it in items)
        # 当天小贴士
        tips = [str(x).strip() for x in (d.get("tips") or []) if str(x).strip()]
        if tips:
            lines.append("\n- **小贴士**：\n")
            lines.extend(f"  - {t}\n" for t in tips)

    b = budget or {}
    if b.get("total"):
        people = int(req.get("adult_count") or 0) + int(req.get("children_count") or 0) or 1
        total = float(b.get("total") or 0)
        per = total / people
        # 和快速通道的 _build_budget 写法一样：表头写人数、晚数、间数、城市数，每一项后面括号里写怎么算的
        day_count = int(req.get("travel_days") or 0) or len(days) or 1
        nights = max(day_count - 1, 1)
        rooms = max((people + 1) // 2, 1)
        city_count = len({str(d.get("city")).strip() for d in days
                          if str(d.get("city") or "").strip()}) or 1
        transport_cost = float(b.get("transport") or 0)
        accommodation_cost = float(b.get("accommodation") or 0)
        food_cost = float(b.get("food") or 0)
        attractions_cost = float(b.get("attractions") or 0)
        misc_cost = float(b.get("misc") or 0)
        total_legs = len(transport_legs or [])
        # 说明要和钱是怎么来的对上：有几段是真实票价就写几段，剩下的是估的。
        # 自驾、没拿到报价的航班都没有票价，这时还写"各段票价"，就把估算说成真实价格了
        priced = min(sum(1 for v in (leg_prices or {}).values() if float(v or 0) > 0), total_legs)
        if not total_legs:
            transport_detail = "本地游玩，无城际交通段"
        elif leg_prices is None or priced == total_legs:
            transport_detail = f"{total_legs} 段 × 各段票价"
        elif priced:
            # 照实写多少段是估的
            transport_detail = f"{priced}/{total_legs} 段实时票价，{total_legs - priced} 段按均价估算"
        else:
            transport_detail = f"{total_legs} 段暂无实时票价，按估算计入"
        hotel_price = (accommodation_cost / (nights * rooms)) if nights * rooms else 0.0
        hotel_detail = (f"各城均价 {hotel_price:.0f} 元" if hotels
                        else f"各城估算 {hotel_price:.0f} 元/晚（实时房价不可用）")
        bmax = req.get("budget_max")
        if isinstance(bmax, (int, float)) and bmax > 0:
            # 给出结论
            verdict = "人均未超预算" if per <= bmax else "人均超预算（建议下调住宿档位或减天数）"
        else:
            verdict = "未提供预算上限，仅作参考"
        # 门票说明也要和金额对上：没有来源字段时（比如快速通道的预算）写估算的说法，
        #   不然模型传了真实票价时，金额按真实价算，说明却写"按 200元/人/天 估算"，前后矛盾
        ticket_note = (f"（实时票价合计 {attractions_cost / people:.0f} 元/人）"
                       # 真实票价和估算写法不同
                       if b.get("attractions_source") == "real" else "（按 200元/人/天 估算）")
        lines.append(
            # 总览：人数、晚数、房间、城市
            f"\n### 预算明细（{people} 人 / {nights} 晚 / {rooms} 间房 / {city_count} 城）\n"
            f"- **交通费用**：{transport_cost:.2f} 元"
            f"（人均 {transport_cost / people:.0f} 元，{transport_detail}）\n"
            f"- **住宿费用**：{accommodation_cost:.2f} 元"
            f"（{rooms} 间 × {nights} 晚 × {hotel_detail}）\n"
            f"- **餐饮费用**：{food_cost:.2f} 元（150元/人/天）\n"
            f"- **景点门票**：{attractions_cost:.2f} 元{ticket_note}\n"
            f"- **其他杂费**：{misc_cost:.2f} 元\n"
            f"**总计：{total:.2f} 元（{people} 人总价）｜人均：{per:.2f} 元**\n"
            f"预算结论：{verdict}\n"
        )
    else:
        app_logger.warning("⚠️ 行程渲染时缺少预算数据，本轮不输出预算明细（避免编造数字）")
    return "".join(lines).strip()


# 规划类的回复是整段算好以后才发的（要先清理、换卡片说明、补天气、拼行程），这里只决定"多快露出来"。
# 最早：每次 48 个字、隔 25 毫秒，一秒近 2000 字，看着是一下子蹦出来的。
# 后来：每 30 毫秒 6 个字，但整段压在 2.5 秒内——两三千字的行程一秒上千字，还是"刷"一下就完了。
# 现在：按字速发，默认每秒 80 字左右（和模型真流式差不多），再长的正文 RENDER_MAX_SECONDS 秒内发完。
#   代价：长行程从 2.5 秒变成最多 20 秒，这段时间里"行程清单"要等正文发完才开始生成
_RENDER_TICK = 0.04
_RENDER_CPS = settings.render_chars_per_second
_RENDER_MAX_SECONDS = settings.render_max_seconds


# 算每次发几个字、隔多久发一次
def render_plan(length: int, cps: float | None = None, max_seconds: float | None = None) -> tuple[int, float]:
    """一段 length 个字的正文怎么发：(每次发几个字, 每次隔几秒)。cps <= 0 表示不控速，一次发完"""
    cps = _RENDER_CPS if cps is None else cps
    max_seconds = _RENDER_MAX_SECONDS if max_seconds is None else max_seconds
    if cps <= 0 or length <= 0:
        return max(length, 1), 0.0
    step = max(1, round(cps * _RENDER_TICK))
    if max_seconds > 0:
        step = max(step, -(-length // max(1, int(max_seconds / _RENDER_TICK))))
    return step, _RENDER_TICK


async def _push_rendered(stream: EventStream, text: str) -> None:
    """把整段文字分成小段一点点发出去，看起来像在打字（节奏见上面的说明和 render_plan）"""
    step, delay = render_plan(len(text))
    for i in range(0, len(text), step):
        stream.push(make_event(ROLE_ASSISTANT, text[i:i + step]))
        if delay and i + step < len(text):
            await asyncio.sleep(delay)
