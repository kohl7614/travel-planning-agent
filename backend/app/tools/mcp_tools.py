"""
按名字从 MCP 工具里挑出某一类（酒店、航班、高铁、驾车、天气、搜索、日期）

这些工具大多是给代码用的：卡片、直查通道、快速通道自己去调，拿到原文再解析（解析的函数在 mcp_parsers.py）。
真正交给模型的只有搜索和日期两个，在 step_config 里挑
"""
from typing import List
from langchain_core.tools import BaseTool
from app.mcp_core.client import get_mcp_client
from app.utils.logger import app_logger


async def get_all_mcp_tools() -> List[BaseTool]:
    """所有 MCP 服务的全部工具"""
    manager = await get_mcp_client()
    tools = await manager.get_tools()
    app_logger.info(f"📦 获取了 {len(tools)} 个 MCP 工具")
    return tools


async def _tools_matching(label: str, *keywords: str) -> List[BaseTool]:
    """工具名（转小写后）里含有任意一个关键词的，挑出来。下面几个 get_*_tools 只是换了关键词"""
    manager = await get_mcp_client()
    # 工具名里带任一关键词就留下
    picked = [t for t in await manager.get_tools() if any(k in t.name.lower() for k in keywords)]
    app_logger.info(f"{label}: {[t.name for t in picked]}")
    return picked


async def get_hotel_tools() -> List[BaseTool]:
    """酒店搜索（find-hotels / aigohotel 的 searchHotels）

    不要高德的 maps_around_search：它是搜周边地点的，返回格式和真正的酒店数据不一样
    """
    return await _tools_matching("🏨 酒店工具", "find-hotels", "searchhotels")


async def get_flight_tools() -> List[BaseTool]:
    """航班（飞常准 VariFlight）：searchFlightsByDepArr 查航班、getFlightPriceByCities 查票价等"""
    return await _tools_matching("✈️ 航班工具", "flight")


async def get_train_tools() -> List[BaseTool]:
    """高铁、火车（12306）：返回原文，交给 parse_ticket_rows 解析"""
    return await _tools_matching("🚄 高铁工具", "train", "ticket", "railway")


async def get_driving_tools() -> List[BaseTool]:
    """自驾路线（高德 maps_direction_driving）"""
    return await _tools_matching("🚗 自驾工具", "maps_direction_driving")


async def get_weather_tools() -> List[BaseTool]:
    """天气（自己写的 weather 服务里的 get_weather_forecast）"""
    return await _tools_matching("🌤️ 天气工具", "get_weather_forecast")


async def get_search_tools() -> List[BaseTool]:
    """旅游信息搜索（自己写的 search 服务里的 search_travel_info）"""
    return await _tools_matching("🔍 搜索工具", "search_travel_info")


async def get_date_tools() -> List[BaseTool]:
    """今天的日期（需求收集时把"明天""下周五"换算成具体日期用）"""
    return await _tools_matching("📅 日期工具", "get-current-date", "gettodaydate")
