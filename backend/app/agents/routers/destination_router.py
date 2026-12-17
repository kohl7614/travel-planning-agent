"""天气数据的结构，以及把 MCP 返回的天气统一成字典

这个文件名是历史遗留：以前这里是一张目的地多 Agent 路由图，后来没人用就删了。
现在只剩天气直查和目的地步天气要用的两样：WeatherForecast 和 _normalize_weather_payload
"""
import json

from pydantic import BaseModel, Field


class WeatherCast(BaseModel):
    """一天的预报（字段和高德的 casts 一样；缺字段就是空字符串，不报错，显示时留空）"""
    date: str = ""
    dayweather: str = ""
    nightweather: str = ""
    daytemp: str = ""
    nighttemp: str = ""
    daywind: str = ""
    daypower: str = ""


class WeatherForecast(BaseModel):
    """整个天气预报的结构（天气直查、目的地步的天气都用它）"""
    city: str = ""
    reporttime: str = ""
    casts: list[WeatherCast] = Field(default_factory=list)


def _normalize_weather_payload(raw) -> dict:
    """把天气工具的返回变成字典

    天气服务是项目自己写的（mcp_core/servers/weather_server.py），每个出口都是 json.dumps，返回的就是一段 JSON 文字。
    MCP 交回来时外面包着内容块列表，所以先用 mcp_text 取出文字再解析。
    以前这里还在认"说明文字 + JSON 混在一起"和"本来就是字典"两种情况，我们自己的服务不会这样返回，删了。
    解析不了会抛异常，调用方（weather_reply._weather_casts）会接住，当作这座城没查到
    """
    from app.tools.mcp_parsers import mcp_text
    data = json.loads(mcp_text(raw))
    return data if isinstance(data, dict) else {}
