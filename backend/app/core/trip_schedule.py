"""行程的时间安排：去几座城、有几段交通、每段哪天走、每座城住几晚

这几件事全项目只在这里算。交通卡片、住宿卡片、预算、快速通道都从这里取，
这样车票日期和酒店晚数才不会互相对不上
"""

_CITY_DELIMS = "，,、"


def _split_cities(destination: str) -> list[str]:
    """把目的地字符串按逗号、顿号拆成城市列表（去掉空的和重复的，保持原来的顺序）"""
    if not destination:
        return []
    flat = destination
    for ch in _CITY_DELIMS:
        flat = flat.replace(ch, " ")
    out: list[str] = []
    for city in flat.split():
        if city not in out:
            out.append(city)
    return out


def ordered_play_cities(departure: str, destination: str) -> list[str]:
    """要游玩、要住宿的城市，按顺序排好（去重）

    出发城市只有在目的地里也写了它的时候才算进来，而且排在最前面（表示先在本地玩）。
    例子：北京→上海 = [上海]；北京→天津、上海 = [天津, 上海]；北京→北京 = [北京]；
    北京→北京、天津 = [北京, 天津]
    """
    cities = _split_cities(destination)
    dep = (departure or "").strip()
    ordered = (([dep] if dep and dep in cities else []) + cities)
    out: list[str] = []
    for c in ordered:
        if c and c not in out:
            out.append(c)
    return out


# 多城串联每座城至少玩 2 天。全项目只认这一个数：目的地步的提醒、行程提交时的拦截都从这里取
_DAYS_PER_CITY = 2


def day_floor(departure: str, destination: str) -> tuple[list[str], int]:
    """多城行程的天数下限：返回 (要游玩的城市, 至少要几天)；只有一座城时下限是 0（不限制）

    以前这条规则写在提示词里让模型自己算，模型会把出发城市也算进去：
    北京出发去上海、天津 4 天，模型说"至少需要 6 天"，然后整轮只顾着劝用户加天数，城市介绍一句都没写
    """
    cities = ordered_play_cities(departure, destination)
    return cities, (len(cities) * _DAYS_PER_CITY if len(cities) > 1 else 0)


def day_shortage_text(city_count: int, need: int, days: int) -> str:
    """天数不够时给用户看的那句提醒（目的地步由代码加在回复最前面，不让模型自己写）"""
    # 先说选了几座城、至少要几天
    return (f"⚠️ 您选了 {city_count} 个目的地，按每座城至少 {_DAYS_PER_CITY} 天算，至少需要 {need} 天，"
            f"目前是 {days} 天。天数不够的话后面生成不了完整行程，"
            f"建议把天数调整到 {need} 天及以上，或者减少目的地。")


def _build_legs(departure: str, cities: list[str]) -> list[tuple[str, str]]:
    """算出要坐的每一段交通：出发地→第一城、城与城之间、最后一城→回出发地

    路线是 [出发地] + 目的地们 + [出发地]，相邻两个城市不一样才算一段，
    所以"北京→北京"这种不算（本地游玩没有城际交通）。
    例子：北京→上海 = 2 段；北京→天津→上海 = 3 段；北京→北京 = 0 段；没填出发地就不加返程
    """
    if not cities:
        return []
    route = [departure] + cities + ([departure] if departure else [])
    return [(a, b) for a, b in zip(route[:-1], route[1:]) if a != b]


def booked_nights(days: int, stations: int) -> list[int]:
    """每座城实际订几晚：按 _stay_nights 分，最晚在返程当天退房（和 hotel_flow._stay_window、快速通道查酒店的算法一样）"""
    out, offset, last_out = [], 0, max(days - 1, 1)
    for night in _stay_nights(days, stations):
        out.append(max(min(offset + night, last_out) - offset, 0))
        offset += night
    return out


# 算一间房的总房费；没查到价格就返回 None
def stay_cost_per_room(departure: str, destination: str, days: int, prices: dict | None) -> float | None:
    """一间房整趟的住宿费：每座城的每晚价 × 这座城实际住的晚数；没报价的城按有报价的城均价算；一家都没有返回 None

    以前预算按"各城每晚价的平均 × 总晚数"算：石家庄 118 元住 1 晚、沧州 142 元住 2 晚，
    住宿卡片上合计 402 元，预算表却写 390 元
    """
    known = {c: float(p) for c, p in (prices or {}).items() if float(p or 0) > 0}
    if not known:
        return None
    avg = sum(known.values()) / len(known)
    cities = ordered_play_cities(departure, destination)
    # 每站房价乘晚数再加总，没查到的按均价算
    return sum(known.get(c, avg) * n for c, n in zip(cities, booked_nights(days, len(cities))))


def _stay_nights(days: int, stations: int) -> list[int]:
    """每座城占几天：全程的晚数平均分给每座城，除不尽的余数给靠前的城，返程那天算在最后一座城

    返回的数加起来正好是总天数：第 i 座城排满这么多天，就坐车去下一座城。实际订几晚看 booked_nights，
    最后一座城返程当天退房，比这里少 1 晚。例子（占几天 → 住几晚）：
    4 天 2 城 [2, 2] → 2、1 晚；5 天 2 城 [2, 3] → 2、2 晚；6 天 3 城 [2, 2, 2] → 2、2、1 晚。

    平分的是晚数不是天数：首尾两天都只有半天，按天数分 5 天 2 城是 [3, 2]，前一座城住 3 晚、后一座只住 1 晚。
    以前第一座城固定 1 晚，加的天数全给后面的城：上海、天津玩 6 天，上海 1 晚、天津 4 晚。
    天数比城市还少时排不下，靠后的城可能分到 0，行程提交时会被多城天数下限拦下，这里不删城市
    """
    if stations <= 0 or days <= 0:
        return []
    if stations == 1:
        return [days]
    per, rem = divmod(max(days - 1, 1), stations)
    out = [per + (1 if i < rem else 0) for i in range(stations)]
    out[-1] += 1
    return out


def _expected_legs(state) -> list[str]:
    """这趟行程应该有哪几段交通，比如 ["北京→上海", "上海→北京"]

    规则和 _build_legs 一样，返程那一段也算：北京→上海 = 2 段，北京→天津→上海 = 3 段，
    北京→北京 = 0 段。没填出发城市就返回空列表。
    "应该有几段"全项目只认这一个函数
    """
    departure = ((state.get("user_requirement") or {}).get("departure_city") or "").strip()
    if not departure:
        return []
    cities = _split_cities(state.get("selected_destination") or "")
    return [f"{a}→{b}" for a, b in _build_legs(departure, cities)]


def _leg_query_date(state: dict, legs: list, cursor: int) -> str:
    """第 cursor 段交通是哪一天坐

    多城行程不能每一段都按出发日去查（人不可能同一天又在重庆、又在北京、又在天津）。规则：
      1. 出发地→第一城：出发当天；
      2. 第 i-1 城→第 i 城：出发日 + 前面几座城住的晚数，也就是到下一座城的第一天；
      3. 最后一段回出发地：行程最后一天。
    每座城住几晚和酒店那边用的是同一个函数（_stay_nights），所以车票日期和酒店日期对得上
    """
    from datetime import date as _date, timedelta as _timedelta
    req = state.get("user_requirement") or {}
    days = int(req.get("travel_days") or 0)
    try:
        start = _date.fromisoformat(str(req.get("departure_date") or "")[:10])
    except Exception:
        return ""
    if days <= 0 or not legs:
        return ""
    c = max(0, min(int(cursor), len(legs) - 1))
    dep = str(req.get("departure_city") or "").strip()
    dest = str(state.get("selected_destination") or "") or str(req.get("destination") or "")
    # 返程那段单独判断：直接定在最后一天，不靠下面算出来的日期碰巧截断到最后一天
    if dep and c == len(legs) - 1 and str(legs[c]).rpartition("→")[2].strip() == dep:
        return (start + _timedelta(days=days - 1)).isoformat()
    # 城市顺序、每城晚数都和住宿那边一样算
    nodes = ordered_play_cities(dep, dest)
    nights = _stay_nights(days, len(nodes) or (len(legs) + 1))
    # 出发城市也在目的地里时，第一站是在本地玩，每一段都要往后挪一站
    shift = 1 if (dep and dep in nodes and nodes[0] == dep) else 0
    offset = sum(nights[:min(c + shift, len(nights))]) if nights else 0
    return (start + _timedelta(days=min(offset, days - 1))).isoformat()


def clock_slot(hour: int) -> int:
    """几点算哪个时段（0 上午、1 中
    午、2 下午、3 晚上）：11 点前上午、14 点前中午、18 点前下午，其余晚上"""
    return 0 if hour < 11 else 1 if hour < 14 else 2 if hour < 18 else 3


def day_frames(state: dict) -> dict[int, list[dict]]:
    """已确认的班次落在第几天、几点走、几点到：{第几天: [班次, …]}，同一天的按出发时刻排好

    每个班次 {code, from, to, dep, arr, dep_slot, arr_slot, rest}，dep/arr 是"18:04"这样的文字，rest 是席别票价。
    哪天坐用 _leg_query_date（和查票、订酒店同一套算法），几点走几点到从 leg_selections 的车次文字里取
    （"G31 18:04-22:58 二等座626元"，高铁、航班卡片和快速通道写的都是这个格式）。
    认不出时刻的段（自驾、没查到班次）不放进来：代码不知道几点走，这一天照旧按原来的规则处理。
    过夜的车（到达时刻比出发早）当天按晚上算，第二天不管
    """
    import re
    from datetime import date
    req = state.get("user_requirement") or {}
    try:
        start = date.fromisoformat(str(req.get("departure_date") or "")[:10])
    except ValueError:
        return {}
    picked = state.get("leg_selections") or {}
    legs = _expected_legs(state)
    out: dict[int, list[dict]] = {}
    for i, leg in enumerate(legs):
        # 从班次文字里抠车次、出发时间、到达时间
        m = re.match(r"^\s*([A-Z0-9]{1,2}\d{1,5})\s+(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*(.*)$",
                     str(picked.get(leg) or ""))
        day = _leg_query_date(state, legs, i)
        if not m or not day:
            continue
        dh, dm, ah, am = (int(m.group(k)) for k in (2, 3, 4, 5))
        frm, _, to = leg.partition("→")
        out.setdefault((date.fromisoformat(day) - start).days + 1, []).append({
            # 车次、起止站、发车和到达时刻，统一成两位数格式
            "code": m.group(1), "from": frm, "to": to, "dep": f"{dh:02d}:{dm:02d}", "arr": f"{ah:02d}:{am:02d}",
            # 发车、到达落在哪个时段；到达比发车早说明跨夜，算晚上
            "dep_slot": clock_slot(dh), "arr_slot": clock_slot(ah) if (ah, am) >= (dh, dm) else 3,
            "rest": m.group(6).strip(),
        })
    for v in out.values():
        v.sort(key=lambda x: x["dep"])
    return out
