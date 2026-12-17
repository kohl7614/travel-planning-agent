"""解析 MCP 返回的原文：12306 车票、航班和票价、高德驾车路线、酒店，还有查询要用的城市 → 机场码 / 城市码 / 坐标表

只负责把文字变成结构化的字段，不调用任何工具。解析不出来就返回空，不编。

每个函数认的格式都对着真实样本写（tests/fixtures/mcp_samples/，由 tools/record_mcp_samples.py 录），
tests/test_mcp_parsers.py 拿这些样本逐字段核对。以前这里有不少"万一字段改名了"的兜底分支
（十几个可能的票价字段名、三种 JSON 套法、正则从原文里抠数字），样本录下来一对，一条都用不上，后来都删了。
服务端哪天真改了格式：重新录一次样本，测试会直接指出哪个字段对不上，再照着改，不要回到"多猜几种"
"""
import ast
import json
import re
from typing import Any


# ===== 12306 结果解析 =====
# 车票工具不给模型用：高铁卡片、直查通道、快速通道都是代码自己调 12306，再用下面这个函数解析
_TRAIN_ROW_RE = re.compile(
    r"^([A-Z]\d{1,4})\s+(.+?)\(telecode:[^)]*\)\s*->\s*(.+?)\(telecode:[^)]*\)\s+"
    r"(\d{2}:\d{2})\s*->\s*(\d{2}:\d{2})\s+历时：(\d{1,2}:\d{2})",
    re.MULTILINE,
)


_SEAT_RE = re.compile(r"^-\s*([^:：]+)[:：]\s*(\S+)\s+([\d.]+)元", re.MULTILINE)


_SEAT_ORDER = ("二等座", "硬座", "一等座", "硬卧", "软卧", "无座")


_TICKET_LIMIT = 15


def mcp_text(raw: Any) -> str:
    """把 MCP 工具的返回变成一段文字。全项目解析 MCP 结果都先过这一步

    MCP 协议本身是 JSON，但工具"返回的内容"是服务端自己写的文字，
    langchain-mcp-adapters 交给我们时还包了一层内容块列表：[{'type': 'text', 'text': '…'}]。
    这里把每块的 text 拼起来；万一拿到的是 (content, artifact) 两项，只取前一项
    """
    if isinstance(raw, tuple) and raw:
        raw = raw[0]
    if isinstance(raw, list):
        return "\n".join(
            # 块可能是字典，也可能是对象
            str(b.get("text") or "") if isinstance(b, dict) else str(getattr(b, "text", b) or "")
            for b in raw
        )
    return str(raw or "")


def parse_ticket_rows(raw: Any) -> list[dict]:
    """解析 12306 返回的原文：每趟车一条（车次、起止站、时刻、历时、各席别票价）"""
    text = mcp_text(raw)
    rows: list[dict] = []
    hits = list(_TRAIN_ROW_RE.finditer(text))
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        seats = {
            s.group(1).strip(): (s.group(2).strip(), float(s.group(3)))
            for s in _SEAT_RE.finditer(text[m.end():end])
        }
        rows.append({
            "code": m.group(1), "from": m.group(2).strip(), "to": m.group(3).strip(),
            "dep": m.group(4), "arr": m.group(5), "dur": m.group(6), "seats": seats,
        })
    return rows


# ===== 查航班要用的机场码表和结果解析 =====
# searchFlightsByDepArr 的 dep/arr 一定要传机场码：传 dep=BJS 返回"暂无数据"，传 dep=PEK 才有结果。
# 所以不能和票价工具共用城市码。表里没有的城市不走直查
_CITY_AIRPORT = {
    "北京": "PEK", "上海": "SHA", "广州": "CAN", "深圳": "SZX", "成都": "CTU",
    "杭州": "HGH", "武汉": "WUH", "西安": "XIY", "南京": "NKG", "重庆": "CKG",
    "长沙": "CSX", "厦门": "XMN", "福州": "FOC", "青岛": "TAO", "昆明": "KMG",
    "天津": "TSN", "郑州": "CGO", "哈尔滨": "HRB", "沈阳": "SHE", "大连": "DLC",
    "三亚": "SYX", "海口": "HAK", "桂林": "KWL", "贵阳": "KWE", "南宁": "NNG",
    "丽江": "LJG", "大理": "DLU", "西双版纳": "JHG", "张家界": "DYG", "拉萨": "LXA",
    "乌鲁木齐": "URC", "喀什": "KHG", "敦煌": "DNH", "呼和浩特": "HET", "银川": "INC",
    "西宁": "XNN", "兰州": "LHW", "太原": "TYN", "大同": "DAT", "石家庄": "SJW",
    "秦皇岛": "BPE", "济南": "TNA", "烟台": "YNT", "威海": "WEH", "临沂": "LYI",
    "潍坊": "WEF", "合肥": "HFE", "黄山": "TXN", "南昌": "KHN", "赣州": "KOW",
    "温州": "WNZ", "宁波": "NGB", "舟山": "HSN", "台州": "HYN", "义乌": "YIW",
    "无锡": "WUX", "常州": "CZX", "南通": "NTG", "扬州": "YTY", "徐州": "XUZ",
    "珠海": "ZUH", "佛山": "FUO", "惠州": "HUZ", "汕头": "SWA", "梅州": "MXZ",
    "湛江": "ZHA", "北海": "BHY", "泉州": "JJN", "武夷山": "WUS", "洛阳": "LYA",
    "宜昌": "YIH", "衡阳": "HNY", "怀化": "HJJ", "九寨沟": "JZH", "绵阳": "MIG",
    "长春": "CGQ", "延吉": "YNJ", "包头": "BAV", "鄂尔多斯": "DSN",
}


# 票价工具（getFlightPriceByCities）要的是城市码，和上面的机场码不是一回事：
#   北京城市码 BJS、机场码 PEK；上海城市码 SHA（刚好同名）、机场码 SHA 和 PVG。
#   两张表分开放，混着用的话票价一个都查不到
_CITY_IATA = {
    "北京": "BJS", "上海": "SHA", "广州": "CAN", "深圳": "SZX", "成都": "CTU",
    "杭州": "HGH", "武汉": "WUH", "西安": "SIA", "南京": "NKG", "重庆": "CKG",
    "长沙": "CSX", "厦门": "XMN", "福州": "FOC", "青岛": "TAO", "昆明": "KMG",
    "天津": "TSN", "郑州": "CGO", "哈尔滨": "HRB", "沈阳": "SHE", "大连": "DLC",
    "海口": "HAK", "三亚": "SYX", "贵阳": "KWE", "济南": "TNA", "合肥": "HFE",
    "南昌": "KHN", "南宁": "NNG", "太原": "TYN", "兰州": "LHW", "乌鲁木齐": "URC",
}


# 票价的合理范围：低于 80 元多半是燃油费、机建费这种零头，高于 20000 多半是里程或积分，
# 两头都不要，免得把不是票价的数字当成票价显示在卡片上
_PRICE_MIN, _PRICE_MAX = 80.0, 20000.0


def _sane_price(value: Any) -> float:
    """取出票价，再看在不在合理范围里；不合理或者转不出来一律返回 0（调用方当作"价格未知"）"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return num if _PRICE_MIN <= num <= _PRICE_MAX else 0.0


def _variflight_data(text: str) -> list[dict]:
    """飞常准两个接口的返回都是"一句前缀 + Python 字典的文字"（单引号，不是 JSON）：
      searchFlightsByDepArr   → "Flight search results: {'code': 200, 'message': 'Success', 'data': [...]}"
      getFlightPriceByCities  → "Flight prices: {'code': 200, 'message': 'Success', 'data': [...]}"
    json.loads 解析不了，从第一个 { 开始用 ast.literal_eval；code 不是 200、没有 data 都返回空列表
    """
    start = text.find("{")
    if start == -1:
        return []
    try:
        obj = ast.literal_eval(text[start:])
    except (ValueError, SyntaxError):
        return []
    # 格式不对或业务码不是 200
    if not isinstance(obj, dict) or obj.get("code") != 200 or not isinstance(obj.get("data"), list):
        return []
    return [rec for rec in obj["data"] if isinstance(rec, dict)]


def parse_flight_rows(raw: Any) -> list[dict]:
    """解析航班时刻（searchFlightsByDepArr）：每班一条，按起飞时间排好

    时刻表里没有票价（样本里 70 多个字段，一个和价格有关的都没有），票价要另外问 getFlightPriceByCities，
    见 parse_flight_prices。没有航班号或计划起飞时间的那条跳过
    """
    rows: dict[tuple, dict] = {}
    for rec in _variflight_data(mcp_text(raw)):
        code = str(rec.get("FlightNo") or "").strip()
        dep_at = str(rec.get("FlightDeptimePlanDate") or "")
        if not code or len(dep_at) < 16:
            continue
        row = {
            # 航班号和航空公司，去掉"有限公司"
            "code": code, "airline": re.sub(r"(股份)?有限公司$", "", str(rec.get("FlightCompany") or "")),
            # 起降机场
            "from": str(rec.get("FlightDepAirport") or ""), "to": str(rec.get("FlightArrAirport") or ""),
            "date": dep_at[:10], "dep": dep_at[11:16],
            "arr": str(rec.get("FlightArrtimePlanDate") or "")[11:16],
            # 航站楼和准点率
            "terminal": str(rec.get("FlightHTerminal") or ""), "ontime": str(rec.get("OntimeRate") or ""),
            # 经停和航班状态
            "stop": str(rec.get("StopCity") or ""), "state": str(rec.get("FlightState") or ""),
        }
        rows.setdefault((code, row["dep"]), row)
    return sorted(rows.values(), key=lambda r: r["dep"])


def parse_flight_prices(raw: Any) -> tuple[dict[str, float], float]:
    """解析票价（getFlightPriceByCities）→ (按航班号的经济舱最低价, 这条航线的最低价)

    每班的价格按舱位放在 cabins 里：[{'cabinclass': 'C', 'price': 2660}, {'cabinclass': 'Y', 'price': 570}]。
    只认经济舱（cabinclass='Y'），没有经济舱价格就空着，不拿公务舱的价格凑数。
    lowest 是整条航线的最低价，不能拿它当成每一班的价格挨个填上，那就是编了。
    解析不出来返回 ({}, 0.0)，调用方当作"价格未知"
    """
    by_flight: dict[str, float] = {}
    for rec in _variflight_data(mcp_text(raw)):
        no = str(rec.get("flightno") or "").strip().upper()
        econ = [_sane_price(c.get("price")) for c in (rec.get("cabins") or [])
                if isinstance(c, dict) and str(c.get("cabinclass") or "").upper() == "Y"]
        econ = [p for p in econ if p]
        if no and econ:
            by_flight[no] = min(by_flight.get(no, min(econ)), min(econ))
    return by_flight, (min(by_flight.values()) if by_flight else 0.0)


# getFlightPriceByCities 的参数名（_tools.json 里录下的 schema：dep_city / arr_city / dep_date，三个都必填）。
# 以前按关键词猜参数名（"带 arr 的算到达、带 dep 的算出发"），猜法写了两份（这里和航班卡片），现在只认这一套
FLIGHT_PRICE_PARAMS = ("dep_city", "arr_city", "dep_date")


def flight_price_args(tool: Any, date: str, dep_city: str, arr_city: str) -> dict | None:
    """拼票价查询的参数。传进来的是城市码（北京 BJS），不是机场码（北京 PEK）

    工具声明的参数和上面那三个对不上（服务端改了接口）就返回 None：调用方跳过票价、记一条警告，
    不拿猜出来的参数去调。直查通道、快速通道、航班卡片都调这里
    """
    # 取参数说明
    schema = tool.args_schema if isinstance(getattr(tool, "args_schema", None), dict) else {}
    if not set(FLIGHT_PRICE_PARAMS) <= set(schema.get("properties") or {}):
        return None
    return dict(zip(FLIGHT_PRICE_PARAMS, (dep_city, arr_city, date)))


# ===== 多段自驾要用的高德驾车结果解析 =====
# maps_direction_driving 的 origin/destination 要"经度,纬度"，表里有的城市用这里的中心坐标；
# 没有的城市就直接传城市名试试（高德不认就算查询失败、这一段为空，不编坐标）
_CITY_COORD = {
    "北京": "116.407,39.904", "上海": "121.474,31.230", "广州": "113.264,23.129",
    "深圳": "114.057,22.543", "成都": "104.066,30.572", "杭州": "120.155,30.274",
    "武汉": "114.305,30.593", "西安": "108.940,34.341", "南京": "118.796,32.060",
    "重庆": "106.551,29.563", "长沙": "112.938,28.228", "厦门": "118.089,24.479",
    "福州": "119.296,26.074", "青岛": "120.383,36.067", "昆明": "102.833,24.880",
    "天津": "117.190,39.125", "郑州": "113.625,34.746", "哈尔滨": "126.535,45.803",
    "沈阳": "123.431,41.805", "大连": "121.615,38.914", "海口": "110.199,20.044",
    "三亚": "109.508,18.247", "贵阳": "106.630,26.647", "济南": "117.121,36.651",
    "合肥": "117.227,31.821", "南昌": "115.858,28.682", "南宁": "108.366,22.817",
    "太原": "112.549,37.857", "兰州": "103.834,36.061", "乌鲁木齐": "87.617,43.793",
    "呼和浩特": "111.749,40.842", "石家庄": "114.514,38.042", "银川": "106.231,38.487",
    "西宁": "101.778,36.617", "拉萨": "91.140,29.645", "苏州": "120.585,31.299",
    "无锡": "120.312,31.491", "宁波": "121.550,29.875", "温州": "120.699,27.994",
    "珠海": "113.577,22.271", "桂林": "110.290,25.274", "丽江": "100.230,26.872",
    "张家界": "110.479,29.117", "敦煌": "94.662,40.142",
}


_DRIVING_SUMMARY_LIMIT = 3


def _to_float(value: Any) -> float | None:
    """转成数字：高德给的距离、耗时都是字符串（"126006"）；转不了返回 None（不编）"""
    if value is None or value == "":
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _seconds_to_hhmm(seconds: Any) -> str:
    """高德给的耗时是秒，转成 HH:mm；不合法或不是正数返回空字符串"""
    val = _to_float(seconds)
    if val is None or val <= 0:
        return ""
    minutes = int(val) // 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_driving_rows(raw: Any) -> dict:
    """解析 maps_direction_driving 返回的第一条路线（高德默认策略，这里只读，不挑路线）

    真实返回是一段 JSON：{"origin": "...", "destination": "...", "paths": [{"distance": "126006",
    "duration": "6707", "steps": [{"instruction": "沿正义路向北行驶427米右转", ...}]}]}。
    取出 distance（米 → 公里）、duration（秒 → HH:mm）和前几条路段说明；距离和耗时都没有就返回 {}。

    这个 MCP 不返回过路费和红绿灯数（样本里 paths 只有 path/distance/duration/steps 四个字段），
    所以这里不出这两项。以前解析结果里有，但永远是 0，卡片上就成了"过路费 0 元"，等于替用户说了"不收费"
    """
    try:
        data = json.loads(mcp_text(raw))
    except (ValueError, TypeError):
        return {}
    paths = data.get("paths") if isinstance(data, dict) else None
    # 高德默认第一条就是最优路线
    path = paths[0] if isinstance(paths, list) and paths and isinstance(paths[0], dict) else {}
    # 取距离和时长
    distance_m, duration_s = _to_float(path.get("distance")), _to_float(path.get("duration"))
    if distance_m is None and duration_s is None:
        return {}
    out: dict = {}
    if distance_m is not None:
        out["distance_km"] = round(distance_m / 1000.0, 1)
    if duration_s is not None:
        out["duration_text"] = _seconds_to_hhmm(duration_s)
    # 每一步的文字说明
    steps = [str(st.get("instruction") or "").strip() for st in (path.get("steps") or []) if isinstance(st, dict)]
    summary = "；".join([x for x in steps if x][:_DRIVING_SUMMARY_LIMIT])[:120]
    if summary:
        out["summary"] = summary
    return out


# ===== 酒店（aigohotel searchHotels）=====
# 真实返回是 JSON：{"success": true, "code": 2000, "message": "酒店搜索成功", "nextPageToken": "...",
#   "hotelInformationList": [{"name": "...", "address": "...", "starRating": 3.0,
#     "price": {"hasPrice": true, "lowestPrice": 535.0, "message": "查价成功。2晚总价：1,070CNY（约535CNY/晚）"}, ...}]}
# lowestPrice 是每晚价，总价 = 每晚价 × 晚数（样本里 18 家逐家核对过，和 message 里写的总价一致）。
# 不要从 message 里抠数字：价格过千时写成"1,414"，按数字往前抠只能抠到"414"（快速通道以前就是这么错的）

def parse_hotel_rows(raw: Any) -> list[dict]:
    """解析酒店查询结果：每家一条 {name, address, star_rating, price_per_night}

    success 不是 true、没有列表都返回空列表（调用方改成给连锁品牌）。
    hasPrice 为 false 的门店 price_per_night 记 0，调用方当作"价格未知"
    """
    try:
        data = json.loads(mcp_text(raw))
    except (ValueError, TypeError):
        return []
    if not isinstance(data, dict) or data.get("success") is not True:
        return []
    rows: list[dict] = []
    for h in data.get("hotelInformationList") or []:
        if not isinstance(h, dict) or not str(h.get("name") or "").strip():
            continue
        price = h.get("price") if isinstance(h.get("price"), dict) else {}
        night = _to_float(price.get("lowestPrice")) if price.get("hasPrice") else None
        rows.append({
            "name": str(h["name"]).strip(), "address": str(h.get("address") or "").strip(),
            # 星级和每晚价格，没有就是 0
            "star_rating": _to_float(h.get("starRating")) or 0.0, "price_per_night": night or 0.0,
        })
    return rows
