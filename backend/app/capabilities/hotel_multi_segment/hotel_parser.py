"""把酒店 MCP 返回的原文解析成门店候选或品牌候选

这是全项目唯一一份酒店解析代码，hotel_multi_segment 每段查完都用它解析。

解析分两层：先按真实样本的格式取（mcp_parsers.parse_hotel_rows），取不到再走兼容解析
（在返回里找"最像酒店记录"的那组字典，按几种可能的字段名取值，中英文都认）。
两层都取不到门店，就返回空列表，由调用方改成给连锁品牌（brand_fallback）
"""
import json
import re
from datetime import date as _date
from typing import Any, Optional

from langchain_core.tools import BaseTool

from app.capabilities.hotel_multi_segment.hotel_skill_schema import HotelBrand, HotelOption
from app.tools.mcp_parsers import mcp_text, parse_hotel_rows
from app.tools.mcp_tools import get_all_mcp_tools
from app.utils.logger import app_logger

# ==================== 查不到报价时给的连锁品牌 ====================
# 每个档位几个常见的连锁品牌（大家都知道的，不写具体门店和实时价格，免得和真实报价搞混）。
# 全项目只有这一份，快速通道给品牌时也从这里取
_BRANDS: dict[str, list[str]] = {
    "economy_hotel": ["如家", "汉庭", "7 天", "锦江之星", "格林豪泰", "莫泰"],
    "star_hotel": ["希尔顿", "万豪", "洲际", "香格里拉", "凯悦", "雅高"],
    "hostel": ["花间堂", "途家民宿", "小猪民宿", "美团民宿"],
    "youth_hostel": ["国际青年旅舍（YHA）", "万里路青年旅舍", "如家青旅"],
}
# priceLevel 的文字 → 档位（认不出来一律按经济型）
_LEVEL_HINTS = (
    ("youth_hostel", ("青年", "青旅", "YHA")),
    ("hostel", ("民宿", "客栈", "公寓")),
    ("star_hotel", ("星级", "高端", "豪华", "五星", "四星", "舒适")),
    ("economy_hotel", ("经济", "快捷", "低", "预算")),
)
# 档位 → 查酒店时 starRatings 传什么（高预算 [4.5,5.0]，低预算 [0.0,3.0]）
_STAR_RATINGS = {
    "economy_hotel": [0.0, 3.0],
    "star_hotel": [4.5, 5.0],
    "hostel": [0.0, 5.0],
    "youth_hostel": [0.0, 5.0],
}

# 酒店查询工具：按名字找（和 app/tools/mcp_tools.get_hotel_tools 用一样的关键词）
_HOTEL_TOOL_HINTS = ("searchhotels", "find-hotels")

# ==================== 字段可能叫的名字（中英文都认，服务端改了字段名也能解析） ====================
# _NAME_KEYS 存
_NAME_KEYS = ("hotelname", "hotel_name", "hotel", "name", "title", "酒店名称", "店名", "名称")
# 兼容层：总价可能叫这些名字
_TOTAL_KEYS = ("totalprice", "total_price", "totalamount", "total_amount", "total", "总价", "合计", "总计")
_NIGHT_KEYS = (
    "pricepernight", "price_per_night", "nightlyprice", "nightly_price",
    "avgprice", "avg_price", "unitprice", "price", "每晚", "单价", "均价",
)
# 兼容层：评分可能叫这些名字
_RATING_KEYS = ("starrating", "star_rating", "star", "rating", "score", "评分", "星级", "钻级")
_ADDR_KEYS = ("address", "addr", "location", "position", "地址", "位置", "详细地址")
# aigohotel 返回的价格是一个嵌套的对象：
#   "price": {"message":"查价成功。1晚总价：193CNY（约193CNY/晚）","hasPrice":true,"lowestPrice":193.0}
# 所以先取 price 里面的字段
_PRICE_OBJ_KEYS = ("price", "priceinfo", "pricing")
# 价格嵌套对象里，每晚价可能叫这些名字
_PRICE_NIGHT_KEYS = ("lowestprice", "pricepernight", "nightlyprice", "pernightprice", "avgprice")
_PRICE_TOTAL_KEYS = ("totalprice", "totalamount", "total")

# 查询工具找到一次就存起来，下次直接用
_QUERY_TOOL: Optional[BaseTool] = None


# ==================== 档位 / 日期 / 数值小工具 ====================

def _level_of(price_level: str) -> str:
    """档位文字 → 档位（认不出来按经济型）"""
    text = price_level or ""
    for level, hints in _LEVEL_HINTS:
        if any(hint in text for hint in hints):
            return level
    return "economy_hotel"


def stay_nights(check_in: str, check_out: str) -> int:
    """住几晚 = 离店日 - 入住日；日期不对或者倒过来了就按 1 晚算"""
    try:
        # 退房减入住
        span = (_date.fromisoformat(str(check_out)[:10]) - _date.fromisoformat(str(check_in)[:10])).days
        return span if span > 0 else 1
    except ValueError:
        return 1


def _to_number(value: Any) -> float:
    """从任意形态取值里抠出数字（'¥302' / '302元' / '4.5分' / 302 → 302.0）；取不到返回 0"""
    if isinstance(value, (int, float)):
        return float(value)
    hit = re.search(r"\d+(?:\.\d+)?", str(value or ""))
    return float(hit.group()) if hit else 0.0


# ==================== 第 1 种：直接当 JSON 解析 ====================

def _load_structured(text: str) -> Any:
    """把返回的文字解析成 Python 对象（整段当 JSON）"""
    try:
        return json.loads((text or "").strip())
    except (ValueError, TypeError):
        return None


# ==================== 第 2 种：按可能的字段名去取 ====================

def _pick(record: dict, keys: tuple[str, ...]) -> Any:
    """按几种可能的字段名取值（不区分大小写和下划线）；取不到返回 None"""
    # 字段名统一一下：去掉下划线和空白，转小写
    flat = {"".join(str(k).replace("_", "").split()).lower(): v for k, v in record.items()}
    for key in keys:
        value = flat.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def _as_text(value: Any) -> str:
    """任意取值转文本"""
    return str(value).strip()


def _numeric(record: dict, keys: tuple[str, ...]) -> float:
    """按几种可能的字段名取一个数字（跳过字典和列表，免得把嵌套的 price 对象当成价格）"""
    # 字段名统一一下：去掉下划线和空白，转小写（和 _pick 一样）
    flat = {"".join(str(k).replace("_", "").split()).lower(): v for k, v in record.items()}
    for key in keys:
        value = flat.get(key)
        if isinstance(value, (int, float, str)) and _to_number(value):
            return _to_number(value)
    return 0.0


def _price_pair(record: dict, nights: int) -> tuple[float, float]:
    """取（总价, 每晚价格）：先看嵌套的 price 对象，再看普通字段，缺一个就按晚数换算出来

    aigohotel 的 price 是个对象，里面有 lowestPrice（每晚价），所以：
    lowestPrice 当每晚价格；没给总价就用 每晚价格 × 晚数 算
    """
    total = night = 0.0
    # 先找价格的嵌套对象
    nested = next((v for v in (_pick(record, (k,)) for k in _PRICE_OBJ_KEYS) if isinstance(v, dict)), None)
    if nested:
        night = _numeric(nested, _PRICE_NIGHT_KEYS)
        total = _numeric(nested, _PRICE_TOTAL_KEYS)
    # 没取到就在外层再找
    total, night = total or _numeric(record, _TOTAL_KEYS), night or _numeric(record, _NIGHT_KEYS)
    if not total and night:
        total = night * nights
    elif total and not night:
        night = total / nights
    return total, night


def _record_score(record: dict) -> int:
    """看一个字典有多像酒店记录：名称、价格、评分、地址这几类字段对上的越多越像"""
    return sum(1 for keys in (_NAME_KEYS, _NIGHT_KEYS, _RATING_KEYS, _ADDR_KEYS)
               if _pick(record, keys) not in (None, "", [], {}))


def _best_record_list(node: Any, depth: int = 0) -> list[dict]:
    """在数据里一层层找最像酒店列表的那组字典（按平均像不像打分，免得选中城市列表、分页信息这类数组）"""
    best: list[dict] = []
    best_score = 0
    if depth > 6:
        return best
    if isinstance(node, dict):
        for value in node.values():
            found = _best_record_list(value, depth + 1)
            score = sum(_record_score(item) for item in found) / len(found) if found else 0
            if found and score > best_score:
                best, best_score = found, score
    elif isinstance(node, list):
        dicts = [item for item in node if isinstance(item, dict)]
        if dicts:
            avg = sum(_record_score(item) for item in dicts) / len(dicts)
            # 平均要对上名称、价格、评分、地址里的两类以上，才算是酒店列表
            if avg >= 2:
                return dicts
        for item in node:
            found = _best_record_list(item, depth + 1)
            score = sum(_record_score(r) for r in found) / len(found) if found else 0
            if found and score > best_score:
                best, best_score = found, score
    return best


# ==================== 一条原始记录 → HotelOption（价格统一换算） ====================

def _normalize_hotel(record: dict, index: int, nights: int) -> Optional[HotelOption]:
    """一条记录 → HotelOption：必须有门店名；价格用 _price_pair 统一"""
    name = _as_text(_pick(record, _NAME_KEYS))
    if not name:
        return None
    total, night = _price_pair(record, nights)
    return HotelOption(
        hotel_id=f"h{index}",
        hotelName=name,
        totalPrice=total,
        pricePerNight=night,
        starRating=_to_number(_pick(record, _RATING_KEYS)),
        address=_as_text(_pick(record, _ADDR_KEYS)),
    )


def hotels_from_raw(raw: Any, nights: int, limit: int) -> list[HotelOption]:
    """原文 → 门店候选（两种解析都试；都解析不出来返回空列表，调用方改成给品牌）

    1. 先按真实样本里的格式取（mcp_parsers.parse_hotel_rows，快速通道也走这里）。每晚价是 lowestPrice，
       总价 = 每晚价 × 晚数；
    2. 取不到再走兼容解析（上面那套按字段名找的代码）：酒店 MCP 不稳定，返回的结构不一定总和样本一样。
       以前只凭两份正常返回的样本就把这一层删了，证据不够，后来原样恢复。
       走到这一层会打警告、记指标 knowgo_mcp_parse_fallback_total{tool="searchHotels"}：
       哪天想再删，先看这个数是不是一直为 0
    """
    rows = parse_hotel_rows(raw)
    options = [HotelOption(
        hotel_id=f"h{i}", hotelName=r["name"], pricePerNight=r["price_per_night"],
        # 总价按晚数算，再加评分和地址
        totalPrice=r["price_per_night"] * max(1, nights), starRating=r["star_rating"], address=r["address"],
    ) for i, r in enumerate(rows, 1)]
    if not options:
        text = mcp_text(raw)
        structured = _load_structured(text)
        records = _best_record_list(structured) if structured is not None else []
        options = [opt for i, rec in enumerate(records, 1)
                   if (opt := _normalize_hotel(rec, i, nights)) is not None]
        if options:
            from app.core.metrics import MCP_PARSE_FALLBACK
            MCP_PARSE_FALLBACK.labels("searchHotels").inc()
            # 记一条
            app_logger.warning(f"🏨 酒店返回的格式和样本不一样，已走兼容解析：原始 {len(text)} 字 → {len(options)} 家")
    app_logger.info(f"🏨 酒店解析：门店候选 {len(options)} 个（取前 {limit} 个）")
    return options[:limit]


def brand_fallback(price_level: str) -> list[HotelBrand]:
    """查不到实时报价时，按档位给几个常见连锁品牌（不编门店和价格）"""
    level = _level_of(price_level)
    return [HotelBrand(brand_id=f"b{i}", brandName=name)
            for i, name in enumerate(_BRANDS[level], 1)]


# ==================== 找酒店查询工具、拼参数 ====================

async def resolve_hotel_tool() -> Optional[BaseTool]:
    """找到酒店查询工具：名字里有 searchhotels 或 find-hotels 的（和 get_hotel_tools 一样）

    要用 get_all_mcp_tools() 拿到的原始工具，因为这里要解析返回的完整原文
    """
    global _QUERY_TOOL
    if _QUERY_TOOL is not None:
        return _QUERY_TOOL
    for item in await get_all_mcp_tools():
        name = getattr(item, "name", "").lower()
        if any(hint in name for hint in _HOTEL_TOOL_HINTS):
            _QUERY_TOOL = item
            app_logger.info(f" 复用酒店查询工具：{item.name}")
            return _QUERY_TOOL
    app_logger.warning("⚠️ 未找到酒店查询工具（searchHotels / find-hotels），将走品牌兜底")
    return None


def build_args(
    tool: BaseTool, city: str, check_in_date: str, nights: int,
    guest_count: int, price_level: str, max_options: int,
) -> dict:
    """拼查酒店的参数（aigohotel searchHotels 的参数是嵌套的）

    searchHotels 必填 originQuery、place、placeType（填"城市"这类中文），
    入住日期、晚数、人数放在 checkInParam 里，星级筛选放在 filterOptions 里，条数放在 size 里
    """
    stars = _STAR_RATINGS[_level_of(price_level)]
    return {
        "originQuery": f"{city} {price_level}酒店 {nights}晚 {guest_count}人",
        "place": city, "placeType": "城市",
        "checkInParam": {
            "checkInDate": check_in_date, "stayNights": nights, "adultCount": guest_count,
        },
        "filterOptions": {"starRatings": stars},
        "size": max_options,
    }


__all__ = [
    "hotels_from_raw",
    "brand_fallback",
    "resolve_hotel_tool",
    "build_args",
    "stay_nights",
]
