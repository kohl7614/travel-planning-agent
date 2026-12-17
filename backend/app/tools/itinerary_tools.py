"""行程和预算工具：检查模型交上来的逐日行程、缺的地方补上、算预算

行程正文不让模型自己写：模型只交结构化的数据，这里检查一遍，执行器再按数据拼出正文和预算表
"""
import re

from langchain.tools import tool, ToolRuntime
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from app.core.state import TravelState
from app.utils.logger import app_logger
from typing import Annotated
from pydantic import BaseModel, Field, ValidationError, ValidationInfo, model_validator
from app.core.trip_schedule import _expected_legs, day_frames

_FILL_MARK = "自由安排："
# ============== 多城天数下限 ==============

def _multi_city_day_floor_error(state) -> str | None:
    """多城行程天数不够（少于 城市数 × 2）时返回拒绝的话，够了返回 None

    这条规则写在代码里，不靠提示词：天数不够就不让行程往下走。下限怎么算只看 trip_schedule.day_floor，
    目的地步的提醒用的也是它，两边说的天数不会对不上
    """
    _req = state.get("user_requirement") or {}
    from app.core.trip_schedule import day_floor
    # 城市按 selected_destination 算（交通段、住宿站都按它）。表单只写了一个城市、到目的地步才改成多城时，
    # 只看 user_requirement.destination 就会漏掉
    cities, need = day_floor(_req.get("departure_city") or "",
                             # 目的地优先用选定的
                             state.get("selected_destination") or _req.get("destination") or "")
    if need and int(_req.get("travel_days") or 0) < need:
        return (f"❌ 您选择了 {len(cities)} 个目的地，至少需要 {need} 天（目的地数 × 2），"
                # 提示语接上一行，给出两个办法
                f"当前需求无法生成完整报告。请将旅行天数调整为 {need} 天及以上，或减少目的地。")
    return None


# ============== 逐日行程的数据结构（Pydantic） ==============
_SLOT_KEYS = ("morning", "noon", "afternoon", "evening")


_SLOT_LABELS = {"morning": "上午", "noon": "中午", "afternoon": "下午", "evening": "晚上"}


# 末日返程怎么认（三条满足一条就算）：
#   1. 写了"返程/回程"，或"返回/回到"后面跟的不是酒店、住处、市区这类本地的地方
#   2. "回/返回/回到/抵达/到达 + 出发城市"，比如"乘城际列车回北京"
#   3. 写了已确认的返程车次号，比如"C2602"
# 以前只认"返程/返回/回程"三个词："乘 C2602 回北京"认不出来，系统又补一条返程，末日出现两次返程；
#   "晚上返回酒店休息"反倒被当成了返程
_RETURN_WORD_RE = re.compile(r"返程|回程|(?:返回|回到)(?!酒店|住处|民宿|宾馆|旅馆|客栈|房间|市区|市中心|景区)")

# 车次文字开头的车次号和出发时刻："C2602 10:05-10:40 二等座54.5元"、"CA1501 08:00-10:10 …"。
# 自驾的文字是"自驾 1213km 12:00"（12:00 是耗时），开头不是车次号，不会被当成出发时刻
_LEG_HEAD_RE = re.compile(r"^\s*([A-Z0-9]{1,2}\d{1,5})\s+(\d{1,2}):(\d{2})")


def _is_return_item(text: str, home: str = "", code: str = "") -> bool:
    """这一条是不是返程。home：出发城市；code：已确认的返程车次号（没有就空着）"""
    if code and code in text:
        return True
    if home and re.search(rf"(?:返回|回到|回|抵达|到达)\s*{re.escape(home)}", text):
        return True
    return bool(_RETURN_WORD_RE.search(text))


def _return_slot(day: dict, home: str = "", code: str = "") -> int | None:
    """末日的返程写在第几个时段（0 上午、1 中午、2 下午、3 晚上），没写返程返回 None"""
    for i, key in enumerate(_SLOT_KEYS):
        if any(_is_return_item(str(x), home, code) for x in (day.get(key) or [])):
            return i
    return None


def _slot_of_leg(leg_text: str) -> int:
    """返程班次几点出发就放哪个时段：11 点前上午、14 点前中午、18 点前下午，其余和看不出时间的放晚上"""
    m = _LEG_HEAD_RE.match(leg_text or "")
    if not m:
        return 3
    hour = int(m.group(2))
    return 0 if hour < 11 else 1 if hour < 14 else 2 if hour < 18 else 3


# ============== 交通日：按已确认班次的出发、到达时刻排时段 ==============
# 以前代码不知道交通日几点走、几点到：提示词让模型"上午先写城际交通"，18:04 的车被写在上午，
# 中午、下午再按目的地城市补上"自由安排"（人其实还在出发地）；返程 09:57 的车被写在晚上，前面照样排了一整天。
# 现在交通日由代码按班次时刻定：哪个时段放班次、哪些时段在路上必须空着、哪些可以空着、哪些要在哪座城安排

_ITEM_CLOCK_RE = re.compile(r"^\s*(\d{1,2})[:：](\d{2})")
_TRAVEL_VERB_RE = re.compile(r"乘|坐|搭|出发|前往|返程|回程|抵达|到达|回")


def _clean_items(value) -> list[str]:
    """一个时段的条目整理成文字列表：嵌套一层的列表摊开，空的、不是文字的丢掉

    以前直接 str(x)：模型传了个空列表，就变成一条"[]"，再被补长成"[]（建议停留 1~2 小时，按现场情况调整）"显示给用户
    """
    out: list[str] = []
    for x in value if isinstance(value, list) else ([value] if value else []):
        for y in (x if isinstance(x, list) else [x]):
            if isinstance(y, str) and y.strip():
                out.append(y.strip())
    return out


def _item_clock(text: str) -> str:
    """条目开头写的时刻，"9:00 外滩" → "09:00"；没写返回空字符串"""
    m = _ITEM_CLOCK_RE.match(text or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def _mentions_leg(text: str, code: str) -> bool:
    """这一条是不是在写这趟车 / 这班飞机：有车次号，还有乘车的动作（"G60科创走廊店"这种酒店名不算）"""
    # 车次前后不能再接字母数字，免得 G4 匹配到 G40
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![0-9])", text or "")) \
        and bool(_TRAVEL_VERB_RE.search(text or ""))


def _leg_item(leg: dict) -> str:
    """代码按已确认班次写的那一条：时刻、车次、起止城市、席别票价都是真实数据，不让模型写"""
    rest = f"，{leg['rest']}" if leg.get("rest") else ""
    # 拼成"几点乘哪趟车、几点到"，格式全书统一
    return f"{leg['dep']} 乘「{leg['code']} {leg['from']}→{leg['to']}」出发，{leg['arr']} 到达{leg['to']}{rest}"


def _slot_plan(legs: list[dict], home: str) -> dict:
    """有班次的那一天，四个时段各怎么处理

    need[i]：req 要有安排 / opt 可以空着（从家出发之前，人还在家）/ empty 必须空着（在车上，或已经返程）；
    city[i]：这个时段人在哪座城（代码补位时用）；fixed[i]：这个时段要放的班次
    """
    need, city, fixed = ["req"] * 4, [""] * 4, {i: [] for i in range(4)}
    cursor = 0
    for n, leg in enumerate(legs):
        a, b = leg["dep_slot"], max(leg["arr_slot"], leg["dep_slot"])
        for s in range(cursor, a):
            need[s] = "opt" if n == 0 and leg["from"] == home else "req"
            city[s] = leg["from"]
        fixed[a].append(leg)
        city[a] = leg["from"] if b > a else leg["to"]
        if home and leg["to"] == home:
            for s in range(a + 1, 4):
                need[s], city[s] = "empty", home
            return {"need": need, "city": city, "fixed": fixed}
        for s in range(a + 1, b):
            need[s] = "empty"
        if b > a:
            city[b] = leg["to"]
        cursor = b + 1
    for s in range(cursor, 4):
        city[s] = legs[-1]["to"] if legs else ""
    return {"need": need, "city": city, "fixed": fixed}


def _apply_frames(days: list, frames: dict, home: str) -> tuple[list, list[str]]:
    """交通日先由代码整理一遍（在检查之前）：

    - 模型写的班次条目一律拿掉，换成代码按已确认班次写的那条，放进出发时刻所在的时段；
    - 必须空着的时段清空；出发那个时段里写在出发时刻之后的、到达那个时段里写在到达时刻之前的删掉（人在车上）；
    - 时段里条目按开头的时刻排好，没写时刻的排在后面（"入住酒店"跟在到达之后）
    """
    fixes: list[str] = []
    out: list = []
    for raw in days or []:
        try:
            n = int(raw.get("day") or 0) if isinstance(raw, dict) else 0
        except (TypeError, ValueError):
            n = 0
        legs = (frames or {}).get(n)
        if not legs:
            out.append(raw)
            continue
        plan, d = _slot_plan(legs, home), dict(raw)
        for i, key in enumerate(_SLOT_KEYS):
            items = _clean_items(d.get(key))
            for leg in legs:
                wrote = [x for x in items if _mentions_leg(x, leg["code"])]
                items = [x for x in items if x not in wrote]
                if wrote and leg not in plan["fixed"][i]:
                    # 记一笔：模型写错时段，代码挪过来
                    fixes.append(f"放第 {n} 天班次 {leg['code']}（模型写在{_SLOT_LABELS[key]}，按 {leg['dep']} 出发改放）")
            # 发车之后到到达之前写的安排：人已经在车上
            late = [x for x in items if any(_item_clock(x) and leg["dep"] <= _item_clock(x) < leg["arr"]
                                            for leg in plan["fixed"][i])]
            early = [x for x in items if any(_item_clock(x) and _item_clock(x) < leg["arr"]
                                             # 只看这个时段到达的班次
                                             for leg in legs if max(leg["arr_slot"], leg["dep_slot"]) == i > leg["dep_slot"])]
            drop = items if plan["need"][i] == "empty" else late + early
            if drop:
                # 记一笔
                fixes.append(f"删第 {n} 天{_SLOT_LABELS[key]} {len(drop)} 条（那时已经在路上或已经返程）")
            items = [x for x in items if x not in drop]
            if plan["fixed"][i]:
                # 把代码写的班次条目放进去，按时间排好
                items = sorted(items + [_leg_item(leg) for leg in plan["fixed"][i]], key=lambda x: _item_clock(x) or "99:99")
            d[key] = items
        out.append(d)
    return out, fixes


def frame_prompt_lines(frames: dict, home: str) -> list[str]:
    """给模型看的交通日安排（提示词里列出来），和 _apply_frames、ItineraryBody 检查用的是同一套规则"""
    # 三种要求对应的说法
    words = {"req": "写具体安排", "opt": "人还在家，可以不写", "empty": "在路上或已经返程，空着"}
    lines = []
    for n in sorted(frames or {}):
        plan = _slot_plan(frames[n], home)
        # 这天坐哪趟车、几点到
        legs = "；".join(f"{x['dep']} 从{x['from']}乘 {x['code']} 出发，{x['arr']} 到{x['to']}" for x in frames[n])
        parts = []
        for i, key in enumerate(_SLOT_KEYS):
            # 必写的时段要说明人在哪座城
            where = f"在{plan['city'][i]}" if plan["need"][i] == "req" and plan["city"][i] else ""
            ride = "有这趟车，" if plan["fixed"][i] else ""
            parts.append(f"{_SLOT_LABELS[key]}{ride}{where}{words[plan['need'][i]]}")
        # 一天一行，并提醒模型班次不用写
        lines.append(f"第 {n} 天（{legs}）：{'；'.join(parts)}。班次那一条系统会自动写，你不要写")
    return lines


def observe_item_chars(days: list) -> None:
    """把模型写的每条行程的字数记进指标（代码写的班次条目、补位的"自由安排"不算）"""
    from app.core.metrics import ITINERARY_ITEM_CHARS
    for d in days or []:
        if not isinstance(d, dict):
            continue
        for key in _SLOT_KEYS:
            for x in _clean_items(d.get(key)):
                if not x.startswith(_FILL_MARK) and "乘「" not in x:
                    ITINERARY_ITEM_CHARS.observe(len(x))


# 每条写到这么多字才算写得具体。少于它的，本轮第一次提交时列出来退回模型重写；第二次照收，不拿套话补长
_RICH_MIN_CHARS = 50


def _short_items(days: list) -> list[str]:
    """模型写得太短的条目（代码写的班次条目、补位的\"自由安排\"不算），写成\"第 2 天下午「16:00 整理行李准备返程」12 字\" """
    out: list[str] = []
    for d in days or []:
        if not isinstance(d, dict):
            continue
        for key in _SLOT_KEYS:
            for x in _clean_items(d.get(key)):
                # 太短，而且不是补位和班次
                if len(x) < _RICH_MIN_CHARS and not x.startswith(_FILL_MARK) and "乘「" not in x:
                    out.append(f"第 {d.get('day')} 天{_SLOT_LABELS[key]}「{x}」{len(x)} 字")
    return out


def _ask_rewrite(runtime, need: int, gaps: list[str], short: list[str],
                 off: list[dict] | None = None, cities: list[str] | None = None) -> Command:
    """本轮第一次提交没写够或写到了路线外：把问题列出来退回模型，不写状态"""
    from app.core.metrics import ITINERARY_REWRITE_ASKS
    for reason, items in (("gaps", gaps), ("short", short), ("off_route", off)):
        if items:
            ITINERARY_REWRITE_ASKS.labels(reason).inc()
    parts = []
    if off:
        where = "；".join(f"第 {x['day']} 天应该在{cities[x['day'] - 1]}" for x in off)
        # 只确认了这几座城的车票和酒店
        parts.append(f"- 写到了路线以外的城市。这趟只确认了{'、'.join(dict.fromkeys(cities))}的车票和酒店，别的城市不能安排，"
                     # 后面带个标记，执行器靠它告诉用户
                     f"也不要写去那里的行程：{where}。{_OFF_ROUTE_MARK}{_off_route_names(off)}。")
    if gaps:
        # 列出来
        parts.append(f"- 没有安排的时段：{'、'.join(g.removeprefix('补') for g in gaps)}（交通日按提示词里的交通日安排写）")
    if short:
        # 告诉模型每条要写什么
        parts.append(f"- 写得太短的条目（每条要写到 60~120 字：去哪、怎么过去、看什么或吃什么、门票或人均、待多久、要注意什么）：\n  "
                     # 最多列 12 条，多的只说还有几条
                     + "\n  ".join(short[:12]) + (f"\n  ……还有 {len(short) - 12} 条" if len(short) > 12 else ""))
    app_logger.warning(f"⚠️ 行程第一次提交退回重写：缺 {len(gaps)} 处、太短 {len(short)} 条"
                       + (f"、路线外 {_off_route_names(off)}" if off else ""))
    return Command(update={"messages": [ToolMessage(
        content=(f"行程还要改一下再交（全程 {need} 天）：\n" + "\n".join(parts)
                 + "\n请改好后重新调用本工具提交全部天数，只提交数据，不要输出正文。"),
        tool_call_id=runtime.tool_call_id)]})


def _submitted_before(state) -> bool:
    """这一轮（最近一条用户消息之后）是不是已经交过一次行程（不管成没成功）"""
    for m in reversed((state or {}).get("messages") or []):
        if getattr(m, "type", None) == "human":
            return False
        # 找到提交工具的回话
        if getattr(m, "type", None) == "tool" and getattr(m, "name", "") == "submit_itinerary_body_tool":
            return True
    return False


_ITEM_MIN_CHARS = 15


PlanItem = Annotated[str, Field(min_length=1)]


class DayPlan(BaseModel):
    """一天的行程：上午、中午、下午、晚上四个时段，再加几条当天的小贴士"""
    day: int = Field(ge=1, description="第几天（从1开始，连续覆盖1~旅行天数）")
    city: str = Field(default="", description="当天所在城市，如“重庆”")
    # 时段"至少 1 条"不写在字段上：末日返程之后的时段可以空着，要知道哪天是末日，得在 ItineraryBody 里查
    morning: list[PlanItem] = Field(default_factory=list, description="上午安排（1~2条，含玩法/看点/门票或耗时）")
    # 中午安排；描述会进工具的参数说明，模型看得到
    noon: list[PlanItem] = Field(default_factory=list, description="中午安排（1~2条，午餐写店名+招牌菜+人均）")
    # 下午安排
    afternoon: list[PlanItem] = Field(default_factory=list, description="下午安排（1~2条，含玩法与建议停留时长）")
    evening: list[PlanItem] = Field(default_factory=list, description="晚上安排（1~2条）")
    # 当天的小贴士
    tips: list[PlanItem] = Field(default_factory=list, description="当天实用小贴士（1~3条：门票/预约/交通接驳/避坑）")


class ItineraryBody(BaseModel):
    """整个行程。检查这几件事：天数不重不漏、每条写得够具体、每个时段有安排、最后一天有返程

    最后一天按返程班次走：返程写在出发时刻所在的时段，返程之前的时段要有安排，之后的时段可以空着。
    人已经坐上车了，不能再给他排"下午逛博物馆"。本地游玩（local）没有返程，末日和平常一样四个时段都要有

    context 里可以带：travel_days 总天数、home 出发城市、return_code 已确认的返程车次号、local 是否本地游玩
    """
    days: list[DayPlan] = Field(min_length=1, description="逐日行程列表，按天序号升序")

    @model_validator(mode="after")
    def _check_days(self, info: ValidationInfo) -> "ItineraryBody":
        """字段各自的检查都过了之后，再查跨天的那几条硬约束"""
        nums = [d.day for d in self.days]
        if len(set(nums)) != len(nums):
            raise ValueError(f"天序号重复：{sorted(nums)}，每天只能出现一次")

        ctx = info.context or {}
        need = ctx.get("travel_days") or 0
        home, code = str(ctx.get("home") or ""), str(ctx.get("return_code") or "")
        local = bool(ctx.get("local"))

        frames = ctx.get("frames") or {}
        for d in self.days:
            # 哪些时段必须有内容：平常四个都要；交通日按班次时刻（_slot_plan）；末日没有班次时刻时，只要返程和它之前的
            required = _SLOT_KEYS
            if frames.get(d.day):
                plan = _slot_plan(frames[d.day], home)
                required = tuple(k for k, s in zip(_SLOT_KEYS, plan["need"]) if s == "req")
                for i, key in enumerate(_SLOT_KEYS):
                    if plan["need"][i] == "empty" and getattr(d, key):
                        # 报错
                        raise ValueError(f"第 {d.day} 天「{_SLOT_LABELS[key]}」要空着：那时已经在路上或已经返程")
                    for leg in plan["fixed"][i]:
                        # 模型没写这趟车
                        if not any(_mentions_leg(str(x), leg["code"]) for x in getattr(d, key)):
                            # 报错，告诉它写在哪
                            raise ValueError(f"第 {d.day} 天的 {leg['code']}（{leg['dep']} 出发）要写在「{_SLOT_LABELS[key]}」")
            elif need and d.day == need and not local:
                ret = _return_slot(d.model_dump(), home, code)
                if ret is None:
                    # 报错，给个例子
                    raise ValueError(f"第 {need} 天（末日）必须包含返程安排，写在返程班次出发时刻所在的时段，"
                                     f"如“10:05 乘 C2602 回北京”")
                required = _SLOT_KEYS[:ret + 1]
            for key in required:
                if not getattr(d, key):
                    # 报错
                    raise ValueError(f"第 {d.day} 天「{_SLOT_LABELS[key]}」没有安排：每个时段至少 1 条")
            if not d.tips:
                # 报错
                raise ValueError(f"第 {d.day} 天缺少 tips：每天至少 1 条实用小贴士（预约/门票/交通接驳/避坑）")
            for key in _SLOT_KEYS + ("tips",):
                for item in getattr(d, key):
                    if len(str(item).strip()) >= _ITEM_MIN_CHARS:
                        continue
                    raise ValueError(
                        # 哪天哪个时段哪一条
                        f"第 {d.day} 天「{_SLOT_LABELS.get(key, '小贴士')}」的条目「{str(item).strip()}」"
                        f"只有 {len(str(item).strip())} 字：每条不少于 {_ITEM_MIN_CHARS} 字"
                        f"（时间/地点 + 玩法或看点 + 价格或时长）"
                    )

        if not need:
            return self

        miss = [d for d in range(1, need + 1) if d not in nums]
        if miss:
            # 报错
            raise ValueError(f"缺少第 {'、'.join(str(d) for d in miss)} 天：必须恰好覆盖第 1~{need} 天")
        if max(nums) > need:
            raise ValueError(f"超出旅行天数：全程仅 {need} 天，却出现第 {max(nums)} 天")
        return self


# 模型交的行程有缺口时，代码补上的安排（按天轮换着用，免得每天都一样）。
# 开头统一写"自由安排："，让用户一眼看出这是系统留的空档建议，不是规划好的具体行程；
# 不写人均、门票、时长这类数字——代码手里没有真实数据，写了就是编的。
# 清单补坐标时也按"自由安排"跳过（itinerary_plan_service._NOT_A_PLACE_RE），不拿泛泛的话去搜地点
_FILL_MARK = "自由安排："
_ITINERARY_FILL: dict[str, tuple[str, ...]] = {
    "morning": (
        _FILL_MARK + "上午在{city}住处附近的街区或公园走走，按体力和天气灵活安排",
        _FILL_MARK + "上午在{city}市区挑一处顺路的小景点慢逛，出发前查好开放时间",
    ),
    "noon": (
        _FILL_MARK + "午餐在{city}就近选一家本地口碑餐馆，避开景点门口的高价店",
        _FILL_MARK + "午餐在{city}吃当地小吃，饭后找地方休息一会儿再出发",
    ),
    "afternoon": (
        _FILL_MARK + "下午在{city}街区闲逛或找家咖啡馆休整，留出体力给晚上",
        _FILL_MARK + "下午在{city}挑一处免费的展馆或公园补充参观，留意闭馆时间",
    ),
    "evening": (
        _FILL_MARK + "晚上在{city}就近吃晚饭，早点回住处休息，留意末班地铁时间",
        _FILL_MARK + "晚上在{city}的步行街或夜市觅食，饭后回住处，方便第二天出行",
    ),
}


def _fill_item(key: str, day: int, city: str) -> str:
    """某个时段空着时补一条默认安排：按天换着用，填上当天的城市"""
    # 取这个时段的说法，没有就用通用的
    variants = _ITINERARY_FILL.get(key) or (_FILL_MARK + "{city}按现场情况灵活安排，注意留出交通时间",)
    return variants[(max(1, day) - 1) % len(variants)].replace("{city}", city or "当地")


_FILL_TIPS: tuple[str, ...] = (
    "提前查询景点开放时间与预约要求，避免现场排队；市内出行优先地铁，避开早晚高峰",
    "当天行程较松，可临时加一处顺路小景点；随身带好身份证与充电宝，注意天气变化",
)


def _fill_tip(day: int, city: str) -> str:
    """某天没写小贴士时补一条，按天换着用"""
    return f"{city or '当地'}：{_FILL_TIPS[(max(1, day) - 1) % len(_FILL_TIPS)].strip()}"


def _day_city_map(state) -> list[str]:
    """每天在哪座城市，比如 ["上海", "苏州", "苏州"]。和住宿晚数用的是同一套算法，所以和订的酒店对得上"""
    from app.core.trip_schedule import ordered_play_cities, _stay_nights
    req = state.get("user_requirement") or {}
    days = int(req.get("travel_days") or 0)
    nodes = ordered_play_cities(
        str(req.get("departure_city") or ""),
        str(state.get("selected_destination") or "") or str(req.get("destination") or ""),
    )
    if not nodes or days <= 0:
        return []
    out: list[str] = []
    for node, night in zip(nodes, _stay_nights(days, len(nodes))):
        out.extend([node] * night)
    return out


def _fill_day_cities(days: list, cities: list[str]) -> list:
    """模型没写 city，或写的不是这张表里的名字（"北京""天津→北京""天津市"）的那几天，按上面算好的城市写上。
    清单标题、查地图都看这个字段：末日写成出发城市，标题就成了"上海·天津·北京"
    """
    out = []
    for raw in days or []:
        if not isinstance(raw, dict) or str(raw.get("city") or "").strip() in cities:
            out.append(raw)
            continue
        try:
            day = int(raw.get("day") or 0)
        except (TypeError, ValueError):
            day = 0
        out.append({**raw, "city": cities[day - 1]} if 0 < day <= len(cities) else raw)
    return out

# ============== 路线检查：行程里只能有已确认路线上的城市 ==============
# 每天在哪座城提示词里列了表（day_cities），模型照样会写别的：用户提过石家庄，车票、酒店都没有，
# 它还是排了第 5 天石家庄、第 6 天北京，清单标题成了"上海·天津·石家庄·北京"。质检也发现不了，所以由代码核对：
# 第一次提交退回模型改，第二次还这么写就删掉，空出来的时段按这天该在的城市补
_GO_TO_WORDS = "前往|去往|赶往|飞往|转往|抵达|到达|乘车去|坐车去|出发去|回到|返回"
# 城市名后面跟的是这些才算真的去那座城。"前往南京东路""前往兰州拉面""回到北京饭店"都不算：
# 这条判定宁可漏也不能误伤，误伤要多等一轮模型，还可能删掉真实内容；漏掉的整天行程有 city 字段那一道查
_GO_TO_END = r"(?=$|[，,。；;、！!？?\s）)]|后|市|方向|[东南西北]?站)"
_OFF_ROUTE_MARK = "路线外城市："


def _day_no(raw) -> int:
    """逐日数据里的第几天，认不出是 0"""
    try:
        return int(raw.get("day") or 0) if isinstance(raw, dict) else 0
    except (TypeError, ValueError):
        return 0


def _day_allowed(n: int, cities: list[str], frames: dict, home: str, need: int) -> set[str]:
    """第 n 天人可能在哪些城市：这天和前一天住的城市（换城那天两边都算）、当天班次的起止城市，首末日还有出发城市"""
    # 前一天和当天的城市，加上当天班次的起止站
    near = set(cities[max(n - 2, 0):n]) | {c for leg in (frames or {}).get(n, []) for c in (leg["from"], leg["to"])}
    return near | ({home} if home and n in (1, need) else set())


# 找出写到路线外城市的日子
def _off_route(days: list, cities: list[str], frames: dict, home: str, need: int) -> list[dict]:
    """模型写到路线外的天：[{"day": 5, "city": "石家庄", "items": [去别的城市的条目], "names": [这些城市]}]

    city 不为空：这天整天写的是别的城市。city 为空、items 不为空：这天的城市写对了，个别条目要去别的城市
    （只算写了"前往石家庄""抵达石家庄后"这种的，"北京烤鸭""南京东路"不算）。
    目的地不在城市表里时（婺源、乌镇这种县镇）不查：去那里要经过别的城市，认不准哪些算路线外
    """
    from app.core.intent import named_cities
    from app.data.cities import CITY_PROVINCE
    if not cities or any(c not in CITY_PROVINCE for c in cities):
        return []
    out: list[dict] = []
    for d in days or []:
        n = _day_no(d)
        if not 0 < n <= len(cities):
            continue
        allowed = _day_allowed(n, cities, frames, home, need)
        wrong = [c for c in named_cities(str(d.get("city") or "")) if c not in allowed]
        hit: dict[str, list[str]] = {}
        for x in (y for key in _SLOT_KEYS for y in _clean_items(d.get(key))):
            for c in CITY_PROVINCE:
                # 提到了这座城，而且不在允许范围
                if c in x and not any(c in a for a in allowed) \
                        and re.search(rf"(?:{_GO_TO_WORDS})[^，。；]{{0,4}}{re.escape(c)}{_GO_TO_END}", x):
                    hit.setdefault(c, []).append(x)
        if wrong or hit:
            # 记下哪天、标错的城市、要删的条目
            out.append({"day": n, "city": wrong[0] if wrong else "", "items": [x for v in hit.values() for x in v],
                        "names": list(dict.fromkeys(wrong + list(hit)))})
    return out


def _off_route_names(off: list[dict]) -> str:
    """路线外的城市，写成"石家庄、北京" """
    return "、".join(dict.fromkeys(c for x in off for c in x["names"]))


# 第二次提交还写到路线外：直接删掉
def _drop_off_route(days: list, off: list[dict], cities: list[str]) -> tuple[list, list[str]]:
    """第二次提交还写到路线外（快速通道没有退回这一步，直接到这里）：

    写错城市的那天，模型写的内容全不要，那天写的都是别的城市；个别条目写错的只删那几条。
    空出来的时段由 _normalize_itinerary_days 按这天该在的城市补，班次由 _apply_frames 按已确认的写回去
    """
    by_day = {x["day"]: x for x in off}
    out, fixes = [], []
    for raw in days or []:
        x = by_day.get(_day_no(raw))
        if x is None:
            out.append(raw)
            continue
        d = dict(raw)
        if x["city"]:
            d.update({key: [] for key in _SLOT_KEYS + ("tips",)}, city=cities[x["day"] - 1])
            fixes.append(f"删第 {x['day']} 天（写成了{x['city']}，路线上没有）")
        else:
            for key in _SLOT_KEYS:
                d[key] = [y for y in _clean_items(d.get(key)) if y not in x["items"]]
            # 记一笔
            fixes.append(f"删第 {x['day']} 天 {len(x['items'])} 条（要去路线外的{'、'.join(x['names'])}）")
        out.append(d)
    return out, fixes


def off_route_note(messages: list) -> str:
    """这一轮代码拦下了路线外的城市、用户又确实提过它：写一句说明。用户没提过的是模型自己想的，不用说

    回复的行程是代码拼的，用户说了"第 5 天去石家庄"，行程里没有，不说一声就是悄悄没办
    """
    names: list[str] = []
    said, this_turn = "", True
    for m in reversed(messages or []):
        kind = getattr(m, "type", None)
        if kind == "human":
            this_turn = False
            said += str(getattr(m, "content", "") or "")
        elif this_turn and kind == "tool":
            # 从回话里抠标记后面的城市名
            names += [c for part in re.findall(rf"{_OFF_ROUTE_MARK}([^。\n]+)", str(getattr(m, "content", "") or ""))
                      for c in part.split("、")]
    asked = [c for c in dict.fromkeys(names) if c in said]
    # 有就告诉用户为什么没安排
    return (f"这次行程里没有安排{'、'.join(asked)}：还没有确认这里的车票和酒店。想去的话直接说「把{asked[0]}加进去」，"
            f"我再按新路线重新查。") if asked else ""


_ITEM_PAD = "（建议停留 1~2 小时，按现场情况调整）"


_BACK_PAD = "，提前 1 小时到站取票安检，按已确认班次乘车返程"


_TIP_PAD = "，请提前在官方渠道核实预约要求与开放时间"


def _return_leg(state) -> str:
    """已确认的返程那一段的车次文字，比如"C2602 10:05-10:40 二等座54.5元"；没选返程就是空串"""
    city = ((state.get("user_requirement") or {}).get("departure_city")) or ""
    # 从最后一段往前找，终点是出发城市的就是返程
    return next((str(v) for k, v in reversed(list((state.get("leg_selections") or {}).items()))
                 if v and city and str(k).endswith(f"→{city}")), "")


def _back_hint(state) -> str:
    """末日缺返程时补的那句话：选好了返程班次就写班次，没有就写"傍晚返程回到某地" """
    back = _return_leg(state)
    if back:
        return f"按已确认班次返程（{back}）"
    city = ((state.get("user_requirement") or {}).get("departure_city")) or ""
    return f"傍晚返程回到{city}" if city else ""


def _itinerary_context(state, need: int) -> dict:
    """ItineraryBody 检查时要的 context：总天数、出发城市、返程车次号、是不是本地游玩"""
    m = _LEG_HEAD_RE.match(_return_leg(state))
    return {
        "travel_days": need,
        "home": ((state.get("user_requirement") or {}).get("departure_city")) or "",
        "return_code": m.group(1) if m else "",
        "local": state.get("selected_transport") == "local",
        "frames": day_frames(state),
    }


def _normalize_itinerary_days(
    days: list[dict], need: int, back_text: str = "", cities: list[str] | None = None,
    *, home: str = "", return_code: str = "", back_slot: int = 3, local: bool = False,
    frames: dict | None = None,
) -> tuple[list[dict], list[str]]:
    """按旅行天数把模型交的行程整理一遍：只补缺的、只删不合法的，模型写好的内容一个字不改

    补的内容按天换着用，并写上当天的城市（cities 由 _day_city_map 算好传进来）；
    漏写 city 的天也顺手补上。

    末日：模型写了返程，返程之后的时段不补（人已经走了）；没写返程，就把 back_text 放进
    back_slot 那个时段（按返程班次的出发时刻算，看不出来就是晚上），同样只补它之前的时段。
    home / return_code / local 和 ItineraryBody 的 context 是一回事
    """
    fixes: list[str] = []
    kept: dict[int, dict] = {}
    for raw in days or []:
        if not isinstance(raw, dict):
            continue
        try:
            day = int(raw.get("day") or 0)
        except (TypeError, ValueError):
            continue
        if day < 1 or (need and day > need) or day in kept:
            fixes.append(f"忽略第 {day} 天（越界或重复）")
            continue
        kept[day] = raw
    total = need or (max(kept) if kept else 1)
    out: list[dict] = []
    for day in range(1, total + 1):
        d = dict(kept.get(day) or {})
        d["day"] = day
        if not str(d.get("city") or "").strip() and cities and 0 < day <= len(cities):
            d["city"] = cities[day - 1]
            fixes.append(f"补第 {day} 天城市（{cities[day - 1]}）")
        if day not in kept:
            fixes.append(f"补第 {day} 天")
        # 交通日按班次时刻定哪些时段要补、在哪座城补（frames 由 trip_schedule.day_frames 算）
        plan = _slot_plan(frames[day], home) if frames and frames.get(day) else None
        is_last = bool(need) and day == need and not local and plan is None
        for key in _SLOT_KEYS:
            items = _clean_items(d.get(key))
            # 太短的条目补一截。末日的返程条目补的是乘车提醒，不能补成"建议停留 1~2 小时"
            d[key] = [x if len(x) >= _ITEM_MIN_CHARS
                      # 太短就补一句，返程条目补返程的话
                      else x + (_BACK_PAD if is_last and _is_return_item(x, home, return_code) else _ITEM_PAD)
                      for x in items]
        # 末日先找返程，找不到就按班次时刻放一条；返程之后的时段不补
        fill_upto = len(_SLOT_KEYS) - 1
        if is_last:
            ret = _return_slot(d, home, return_code)
            if ret is None:
                back = back_text or "傍晚按已确认的交通班次返程"
                if len(back) < _ITEM_MIN_CHARS:
                    back += _BACK_PAD
                ret = back_slot if 0 <= back_slot < len(_SLOT_KEYS) else len(_SLOT_KEYS) - 1
                d[_SLOT_KEYS[ret]] = d[_SLOT_KEYS[ret]] + [back]
                fixes.append(f"补第 {day} 天返程（{_SLOT_LABELS[_SLOT_KEYS[ret]]}）")
            fill_upto = ret
        for i, key in enumerate(_SLOT_KEYS):
            # 只给空着的时段补一条；模型写了内容的时段原样保留。
            # 不为了凑两条去加通用句，同一个时段并排两条会让人以为安排重复了
            if plan and plan["need"][i] == "empty":
                d[key] = []
            elif not d[key] and (plan["need"][i] == "req" if plan else i <= fill_upto):
                # 填一条"自由安排"
                d[key] = [_fill_item(key, day, (plan["city"][i] if plan else "") or str(d.get("city") or ""))]
                fixes.append(f"补第 {day} 天{_SLOT_LABELS[key]}")
        tips = _clean_items(d.get("tips"))
        tips = [x if len(x) >= _ITEM_MIN_CHARS else x + _TIP_PAD for x in tips]
        d["tips"] = tips or [_fill_tip(day, str(d.get("city") or ""))]
        if not tips:
            fixes.append(f"补第 {day} 天小贴士")
        out.append(d)
    return out, fixes


def _fix_kind(fix: str) -> str:
    """规范化记录的一条（"补第 4 天中午"）属于哪一类，给指标 knowgo_itinerary_fixes_total 用"""
    if fix.startswith(("忽略", "删")):
        return "dropped"
    if fix.startswith("放") and "班次" in fix:
        return "leg"
    if "返程" in fix:
        return "return"
    if "小贴士" in fix:
        return "tips"
    if "城市" in fix:
        return "city"
    if any(fix.endswith(label) for label in _SLOT_LABELS.values()):
        return "slot"
    return "day"


def record_fixes(fixes: list[str]) -> None:
    """把规范化补了哪些地方记进指标（状态机和快速通道都调这个）"""
    from app.core.metrics import ITINERARY_FIXES
    for fix in fixes:
        ITINERARY_FIXES.labels(_fix_kind(fix)).inc()


def _errors_text(e: ValidationError) -> str:
    """校验错误写成一行：字段上的错带位置（days.3.noon → …），整体检查的错只写原因"""
    parts = []
    for it in e.errors()[:5]:
        msg = str(it["msg"]).removeprefix("Value error, ")
        loc = ".".join(str(x) for x in it["loc"])
        parts.append(f"{loc} → {msg}" if loc else msg)
    return "；".join(parts)


@tool
def submit_itinerary_body_tool(
        days: list[dict],
        runtime: ToolRuntime[None, TravelState] = None
) -> Command:
    """提交结构化逐日行程；校验通过后由系统渲染正文与预算表。
    仅提交数据，禁止自行编写行程正文或预算表格，正文、预算明细表由系统按结构渲染。

    参数说明：
    - days: 逐日行程列表，单条样例
      {"day": 1, "city": "北京",
       "morning": ["09:00 「天安门广场」观升旗（提前1小时到，安检排队约20分钟；广场免费，故宫需提前7天预约）"],
       "noon": ["12:00 前门大街「四季民福」烤鸭，招牌酥皮烤鸭+芥末鸭掌，人均约150元"],
       "afternoon": ["14:00 「故宫博物院」中轴线游览（午门进、神武门出，重点看太和殿与珍宝馆，建议停留3小时，门票60元）"],
       "evening": ["18:00 什刹海「烤肉季」铜锅涮肉，人均约120元，2人铜锅+麻酱烧饼"],
       "tips": ["故宫、国博需实名预约，建议出发前7天在官方小程序抢票", "地铁1号线天安门东站出站最便捷，天安门周边不可停车"]}
    硬约束：每个时段至少1条，每条不少于15字（建议写到40~80字，原样显示在正文和行程清单里）；要去的景点、店名写在「」里；每天至少1条tips；天序号覆盖1~旅行天数、不重不漏；
    最后一天必须包含返程，写在返程班次出发时刻所在的时段，返程之后的时段留空（空列表）。
    """
    state = runtime.state
    # 多城天数不够就不收：交上来也排不出完整的行程
    _floor_err = _multi_city_day_floor_error(state)
    if _floor_err:
        app_logger.info(f"[guard] 多目的地天数不足，拒绝提交行程结构：{_floor_err}")
        return Command(update={
            "messages": [ToolMessage(content=_floor_err, tool_call_id=runtime.tool_call_id)]
        })
    need = int(((state.get("user_requirement") or {}).get("travel_days")) or 0)

    # 预算表要跟着行程一起渲染，所以预算还没算的话，这里顺手算一遍，和行程一起写进状态。
    # 模型经常把预算工具和本工具放在同一轮调用，两个并行执行，本工具这时读不到预算
    auto_budget: dict = {}
    if not (state.get("budget") or {}).get("total"):
        _raw = getattr(summarize_budget_tool, "func", None)
        if _raw is not None:
            extra = dict(_raw(runtime=runtime).update or {})
            extra.pop("messages", None)
            auto_budget = extra
            auto_budget.pop("user_requirement", None)
            # 记一条
            app_logger.info("预算缺失（与预算工具同轮并行调用）：已由行程提交工具就地补算并同批落库")

    if not (auto_budget.get("budget") or state.get("budget") or {}).get("total"):
        app_logger.warning("🚫 提交行程结构被拒：预算缺失且就地补算未成功")
        return Command(update={"messages": [ToolMessage(
            content=("❌ 预算尚未计算，无法渲染预算明细表。请先调用 `summarize_budget_tool`"
                     "汇总预算，再调用本工具提交行程结构（顺序：预算 → 行程结构）。"),
            tool_call_id=runtime.tool_call_id)]})

    _cities = _day_city_map(state)
    ctx = _itinerary_context(state, need)
    # 路线外的城市先按模型原样查，_fill_day_cities 之后 city 就看不出来了。第一次提交退回，第二次还这么写就删
    _off = _off_route(days, _cities, ctx["frames"], ctx["home"], need)
    _off_note = ""
    if _off and _submitted_before(state):
        days, _off_fixes = _drop_off_route(days, _off, _cities)
        _off_note = f"{_OFF_ROUTE_MARK}{_off_route_names(_off)}。"
        app_logger.warning(f"⚠️ 第二次提交还写到路线外：{'；'.join(_off_fixes[:6])}")
        record_fixes(_off_fixes)
        _off = []
    days = _fill_day_cities(days, _cities)
    days, _frame_fixes = _apply_frames(days, ctx["frames"], ctx["home"])
    if _frame_fixes:
        # 记一条
        app_logger.warning(f"⚠️ 交通日按已确认班次整理 {len(_frame_fixes)} 处：{'；'.join(_frame_fixes[:6])}")
        record_fixes(_frame_fixes)
    observe_item_chars(days)
    _short = _short_items(days)

    try:
        body = ItineraryBody.model_validate({"days": days}, context=ctx)
    except ValidationError as e:
        err = _errors_text(e)
        fixed, fixes = _normalize_itinerary_days(
            days, need, back_text=_back_hint(state), cities=_cities,
            home=ctx["home"], return_code=ctx["return_code"],
            # 返程时段、是否本地、交通日信息
            back_slot=_slot_of_leg(_return_leg(state)), local=ctx["local"], frames=ctx["frames"],
        )
        # 缺时段、缺整天、缺小贴士：这一轮第一次交的，先退回模型自己补（补出来的是真安排），
        # 第二次还缺才由代码补"自由安排"。以前一缺就补模板句，行程里一排"自由安排"，看着很空
        gaps = [f for f in fixes if _fix_kind(f) in ("slot", "day", "tips")]
        if (gaps or _short or _off) and not _submitted_before(state):
            app_logger.warning(f"⚠️ 行程结构未过校验（本轮第 1 次提交）：{err}")
            return _ask_rewrite(runtime, need, gaps, _short, _off, _cities)
        app_logger.warning(f"⚠️ 行程结构未过校验，转由代码规范化（{need} 天）：{err}")
        try:
            body = ItineraryBody.model_validate({"days": fixed}, context=ctx)
        except ValidationError as e2:
            err2 = _errors_text(e2)
            app_logger.warning(f"❌ 规范化后仍未通过（不应发生）：{err2}")
            return Command(update={"messages": [ToolMessage(
                content=(f"行程结构校验失败（全程 {need} 天）：{err2}\n"
                         f"请修正后重新调用本工具提交完整结构（只提交数据，不要输出正文）"),
                tool_call_id=runtime.tool_call_id)]})
        app_logger.warning(f"⚠️ 已由代码规范化 {len(fixes)} 处：{'；'.join(fixes[:6])}")
        record_fixes(fixes)
        fixes_note = f"（系统已按 {need} 天规范化 {len(fixes)} 处空缺）" if fixes else ""
    else:
        if (_short or _off) and not _submitted_before(state):
            return _ask_rewrite(runtime, need, [], _short, _off, _cities)
        fixes_note = ""

    dumped = [d.model_dump() for d in body.days]
    # 记一条
    app_logger.info(f"✅ 行程结构就绪：{len(dumped)} 天（末日含返程）{fixes_note}，正文交由代码渲染")
    return Command(update={
        "messages": [ToolMessage(
            # 告诉模型收到了
            content=(f"✅ 已接收 {len(dumped)} 天行程结构{fixes_note}。{_off_note}正文与预算表由系统渲染，"
                     f"本轮不要再输出任何行程正文、时段列表或预算表格，只回一句邀请语："
                     f"「如需调整（天数/预算/目的地等），直接告诉我即可。」"),
            tool_call_id=runtime.tool_call_id)],
        **auto_budget,
        "itinerary_body": dumped,
        "itinerary": [{"day_number": d["day"]} for d in dumped],
        "current_step": "budget_summarization",
    })


# ============== 预算汇总工具 ==============
@tool
def summarize_budget_tool(
        attraction_tickets: list[dict] = None,
        transport_price_per_person: float = None,
        hotel_price_per_night: float = None,
        hotel_rooms: int = None,
        travel_days: int = None,
        budget_max: float = None,
        runtime: ToolRuntime[None, TravelState] = None
) -> Command:
    """
    汇总各项费用，生成预算明细。
    Args:
        attraction_tickets: 真实门票列表，格式 [{"name": "景点名", "price": 单人票价(元)}]；
                            提取不到真实票价时可省略，门票项回退人均估算法。
        transport_price_per_person: 真实人均交通价（元，取自已选定班次）；
                                    省略时回退 500 元/人估算。
        hotel_price_per_night: 真实每晚房价（元，取自已选定酒店）；
                               省略时回退 300 元/晚估算。
        hotel_rooms: 房间数；省略时按每间2人自动折算（ceil(总人数/2)）。
        travel_days: 不用传。天数以需求为准；用户要改天数时由系统按用户原话处理（回到交通步重新查询），这里传了也不生效。
        budget_max: 覆盖人均预算上限；用户调整预算时必传，省略则使用状态机记录的budget_max。
    预算明细包含：交通费用、住宿费用、餐饮费用、景点门票、其他杂费
    """
    app_logger.info("开始计算预算...")
    state = runtime.state

    def _legs_price_per_person() -> float | None:
        """所有段的人均票价加起来；没价格的段按有价格的段的平均价补上，一段价格都没有就返回 None"""
        # 取已确认的票价，只要大于 0 的
        booked = [float(v) for v in (state.get("leg_prices") or {}).values() if float(v) > 0]
        if not booked:
            return None
        # 卡片上没票、只占了个位的段，还有没拿到报价的航班，都不会写进 leg_prices。
        # 这些段不能按 0 元算，不然多段行程的交通费会少一截。快速通道 _build_budget 也是这么补的
        missing = max(len(_expected_legs(state)) - len(booked), 0)
        return sum(booked) + sum(booked) / len(booked) * missing

    def _hotel_price_per_night_from_book() -> float | None:
        """选好的酒店平均每晚多少钱；一家都没有就返回 None"""
        # 取已确认的房价，只要大于 0 的
        booked = [float(v) for v in (state.get("stay_prices") or {}).values() if float(v) > 0]
        return (sum(booked) / len(booked)) if booked else None

    requirement = state["user_requirement"]
    total_people = requirement["adult_count"] + requirement["children_count"]

    # 天数只认需求里的。以前这里传什么就按什么算，还写回需求：行程按新天数排，已订的车次、酒店日期却是旧的。
    # 改天数现在由 days_change_service 按用户原话处理，会作废旧的交通和住宿
    _asked_days = travel_days
    travel_days = int(requirement["travel_days"])
    if isinstance(_asked_days, int) and _asked_days > 0 and _asked_days != travel_days:
        # 记一条，仍按需求算
        app_logger.warning(f"⚠️ 预算工具收到 travel_days={_asked_days}，和需求的 {travel_days} 天不一致，按需求算")

    import math
    nights = max(travel_days - 1, 1)
    # 房间数：模型给了就用
    rooms = hotel_rooms if isinstance(hotel_rooms, int) and hotel_rooms > 0 \
        else max(math.ceil(total_people / 2), 1)

    # 价格先看 leg_prices / stay_prices，没有再用模型传的，都没有才估。
    # 前两个是用户在卡片上选、或者代码代选时写进去的，都对得上真实候选；模型传的价没法核对。
    # 多段行程里模型常常只报一段的票价，要是它优先，就会把几段的合计盖掉，交通费算少了
    def _arg_price(value) -> float | None:
        return float(value) if isinstance(value, (int, float)) and value > 0 else None

    _transport_pp = _legs_price_per_person() or _arg_price(transport_price_per_person)
    _hotel_pn = _hotel_price_per_night_from_book() or _arg_price(hotel_price_per_night)

    # 一个真实票价都没有时，按每段 500 元/人估，段数越多估得越多（快速通道也是这么估的）。
    # 段数用 _expected_legs 算，返程那段也算在内
    total_legs = len(_expected_legs(state))
    transport_cost = (_transport_pp if _transport_pp and _transport_pp > 0
                      else 500 * max(total_legs, 1)) * total_people
    from app.core.trip_schedule import stay_cost_per_room
    _stay = stay_cost_per_room(requirement.get("departure_city") or "",
                               # 目的地优先用选定的
                               state.get("selected_destination") or requirement.get("destination") or "",
                               travel_days, state.get("stay_prices"))
    accommodation_cost = (_stay * rooms if _stay
                          # 否则按均价估，没有均价按每晚 300 元
                          else (_hotel_pn if _hotel_pn and _hotel_pn > 0 else 300) * nights * rooms)
    food_cost = 150 * travel_days * total_people

    real_tickets = [
        t for t in (attraction_tickets or [])
        # 要有名字和数字价格
        if isinstance(t, dict) and t.get("name") and isinstance(t.get("price"), (int, float)) and t["price"] >= 0
    ]
    if real_tickets:
        attractions_cost = sum(float(t["price"]) for t in real_tickets) * total_people
        ticket_desc = "、".join(f"{t['name']} {t['price']:.0f}元" for t in real_tickets)
    else:
        attractions_cost = 200 * travel_days * total_people
        ticket_desc = f"按 {200}元/人/天 估算"

    misc_cost = 100 * travel_days * total_people
    # 五项加起来就是总价
    total_cost = transport_cost + accommodation_cost + food_cost + attractions_cost + misc_cost
    per_person = total_cost / total_people if total_people else total_cost

    budget_max_eff = (budget_max if isinstance(budget_max, (int, float)) and budget_max > 0
                      else requirement.get("budget_max"))
    if isinstance(budget_max_eff, (int, float)) and budget_max_eff > 0:
        # 给出结论
        verdict = "人均未超预算" if per_person <= budget_max_eff else "人均超预算（建议下调住宿档位或减天数）"
    else:
        verdict = "未提供预算上限，仅作参考"

    budget_breakdown = {
        "transport": transport_cost,
        "accommodation": accommodation_cost,
        "food": food_cost,
        "attractions": attractions_cost,
        # 记下门票钱是真实票价还是估的，渲染预算表时按它写说明，免得金额是真的、说明却写"估算"
        "attractions_source": "real" if real_tickets else "estimated",
        "misc": misc_cost,
        "total": total_cost
    }

    requirement = dict(requirement)
    if isinstance(budget_max_eff, (int, float)) and budget_max_eff > 0:
        requirement["budget_max"] = budget_max_eff

    return Command(update={
        "messages": [
            ToolMessage(
                # 总览：几人、几晚、几间房
                content=f"预算汇总完成（{total_people} 人 / {nights} 晚 / {rooms} 间房）！\n"
                        # 交通费和人均
                        f"   - 交通：{transport_cost:.2f} 元（人均 {transport_cost/total_people:.0f}）\n"
                        # 住宿费
                        f"   - 住宿：{accommodation_cost:.2f} 元（{rooms} 间 × {nights} 晚）\n"
                        f"   - 餐饮：{food_cost:.2f} 元（{150}元/人/天）\n"
                        f"   - 门票：{attractions_cost:.2f} 元（{ticket_desc}）\n"
                        f"   - 其他：{misc_cost:.2f} 元\n"
                        f"总计：{total_cost:.2f} 元（{total_people} 人总价）\n"
                        f"人均：{per_person:.2f} 元\n"
                        f"预算结论：{verdict}"
                        # 模型想改天数时提醒它，改天数不归这个工具管
                        + (f"\n（天数按需求的 {travel_days} 天算；改天数由系统按用户原话处理，不能在这里改）"
                           # 只有传的天数和需求不一样才提醒
                           if isinstance(_asked_days, int) and _asked_days > 0 and _asked_days != travel_days else ""),
                tool_call_id=runtime.tool_call_id
            )
        ],
        "budget": budget_breakdown,
        "user_requirement": requirement,
    })
