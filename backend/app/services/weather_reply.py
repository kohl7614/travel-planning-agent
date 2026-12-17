"""天气都由代码查：用户直接问天气时，代码查高德再拼成文字；目的地推荐那一步后面的天气也在这里生成，模型写的天气一律不用"""
import asyncio
from datetime import date, timedelta
from langchain_core.messages import HumanMessage
from app.core.events import make_event, ROLE_ASSISTANT
from app.core.intent import detect_intent
from app.agents.handoffs.travel_agent import get_llm
from app.utils.logger import app_logger
from app.services.direct_query import _MONTH_DAY_RE, _cities_in, _parse_query_date
from app.services.itinerary_render import _push_rendered
from app.services.reply_cleaning import _strip_model_weather


_WEATHER_CITY_MAX = 3


async def _weather_casts(tool, city: str, log_prefix: str) -> list | None:
    """查一座城的天气预报：成功返回 casts（可能是空列表），失败返回 None，只记日志，不编

    天气直查和目的地步的天气都用它，空列表算不算失败由各自决定
    """
    # 放函数里 import
    from app.agents.routers.destination_router import WeatherForecast, _normalize_weather_payload
    try:
        payload = _normalize_weather_payload(await tool.ainvoke({"city": city}))
        if payload.get("error"):
            raise RuntimeError(str(payload["error"]))
        return WeatherForecast.model_validate(payload).casts
    except Exception as e:
        app_logger.warning(f"{log_prefix}{city} | {type(e).__name__}: {e}")
        return None

async def try_weather_query(content: str, stream=None, intent=None) -> str | None:
    """闲聊里看出用户在问天气：代码直接查高德、拼成文字，不让模型转述

    问天气但没说哪座城，就追问；查失败了就老实说，不编；不是问天气的返回 None。
    intent 可以从外面传进来，免得再判断一遍；不传就在这里自己判断
    """
    intent = intent or detect_intent(content)
    if not intent.weather_object:
        return None
    cities = _cities_in(content)
    if not cities:
        _ask = ("您想查哪座城市的天气？告诉我城市名就行，"
                "例如：「明天福州天气怎么样」。")
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, _ask))
        return _ask
    try:
        from app.tools.mcp_tools import get_weather_tools
        tools = await get_weather_tools()
        tool = next((t for t in tools if t.name == "get_weather_forecast"), None)
        if tool is None:
            raise RuntimeError("天气工具未加载")
    except Exception as e:
        app_logger.warning(f"[weather] 天气工具未就绪：{type(e).__name__}: {e}")
        # 照实告诉用户
        _fail_text = (f"抱歉，暂时没拿到 **{'、'.join(cities[:_WEATHER_CITY_MAX])}** 的天气数据，"
                      "请稍后再问，或换个更规范的城市名。")
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, _fail_text))
        return _fail_text

    # 看用户问的是哪天：说了日期就只给那天，没说就全给
    asked_day = _parse_query_date(content) if (
        intent.date_word or _MONTH_DAY_RE.search(content)) else ""
    blocks: list[str] = []
    failed: list[str] = []

    # 几座城一起查（以前查完一座再查下一座，城市越多越慢），查完按城市原来的顺序一块块写
    picked_cities = cities[:_WEATHER_CITY_MAX]
    # 几座城一起查，一座慢不会串行等
    results = await asyncio.gather(*(_weather_casts(tool, c, "[weather] 查询失败（不编造）：") for c in picked_cities))
    for city, casts in zip(picked_cities, results):
        if not casts:
            failed.append(city)
            continue
        note = ""
        if asked_day:
            picked = [c for c in casts if c.date == asked_day]
            if picked:
                casts = picked
            else:
                # 告诉用户超出范围
                note = f"（**{asked_day}** 超出预报范围（仅支持未来 4 天），以下为近期天气）\n"
        lines = [f"- {c.date}：白天{c.dayweather}，气温{c.nighttemp}~{c.daytemp}°C，"
                 f"{c.daywind}风 {c.daypower} 级" for c in casts]
        block = note + f"**{city}** 天气（数据来源：高德天气）：\n" + "\n".join(lines)
        blocks.append(block)
        if stream is not None:
            # 天气是一次查回来一整块的，整块推给前端就是"啪"一下出来；分成小段推，看起来才像在打字
            await _push_rendered(stream, ("\n\n" if len(blocks) > 1 else "") + block)
    if not blocks:
        _fail_text = (f"抱歉，暂时没拿到 **{'、'.join(failed)}** 的天气数据，"
                      "请稍后再问，或换个更规范的城市名。")
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, _fail_text))
        return _fail_text
    text = "\n\n".join(blocks)
    if failed:
        _fail_note = f"（**{'、'.join(failed)}** 暂时没查到）"
        text += f"\n\n{_fail_note}"
        if stream is not None:
            stream.push(make_event(ROLE_ASSISTANT, f"\n\n{_fail_note}"))

    # 用户除了天气还问了别的：那部分交给模型补答，天气本身还是代码直接给
    if intent.extra_ask or (content.count("?") + content.count("？")) >= 2:
        extra = await _weather_extra_answer(content)
        if extra:
            text = f"{text}\n\n{extra}"
            if stream is not None:
                stream.push(make_event(ROLE_ASSISTANT, f"\n\n{extra}"))
    return text

async def _weather_extra_answer(content: str) -> str:
    """补答问题里"天气以外"的部分；没有别的问题、或者调用失败，返回空字符串（不影响天气那一段）"""
    prompt = (
        "用户问题里的天气部分已由系统用权威数据回答完毕。"
        "请只回答其中**与天气无关**的其它诉求（如景点怎么玩、美食推荐、行程安排）；"
        # 不许再写天气；没有就回"无需补充"
        "不要再输出任何天气、气温、降雨相关内容。若没有其它诉求，只回复四个字：无需补充。\n\n"
        f"用户问题：{content}"
    )
    try:
        resp = await get_llm().ainvoke([HumanMessage(content=prompt)])
    except Exception as e:
        # 记一条，不影响天气段
        app_logger.warning(f"[weather] 补充回答失败（不影响天气段）：{type(e).__name__}: {e}")
        return ""
    text = _strip_model_weather(str(getattr(resp, "content", "") or "")).strip()
    if not text or (len(text) <= 12 and "无需补充" in text):
        return ""
    return text


# 目的地步用：拿到每座城的天气块
async def _weather_blocks(cities: list[str], start: str, days: int) -> list[tuple[str, str]]:
    """代码查行程那几天的天气，每座城一段：[(城市, 天气文字)]

    返回空列表表示没查到、或者没有能用的预报，不编天气。放在回复的哪里由 destination_reply.merge_city_weather 决定
    """
    cities = [c.strip() for c in cities if c.strip()][:_WEATHER_CITY_MAX]
    if not cities:
        return []
    from app.tools.mcp_tools import get_weather_tools

    try:
        # 找查天气的工具
        tool = next((t for t in await get_weather_tools() if t.name == "get_weather_forecast"), None)
    except Exception as e:
        # 记一条
        app_logger.warning(f"天气工具获取失败，本轮不追加天气（不编造）：{type(e).__name__}: {e}")
        tool = None
    if tool is None:
        app_logger.warning("天气工具未加载，本轮不追加天气（不编造）")
        return []
    try:
        begin = date.fromisoformat(start) if start else None
    except ValueError:
        begin = None
    end = begin + timedelta(days=days - 1) if (begin and days > 0) else None
    # 这一步是在模型答完以后才查天气，用户一直在等；几座城互不影响，一起查，只等最慢的那一座
    parts: list[tuple[str, str]] = []
    # 几座城一起查
    results = await asyncio.gather(*(_weather_casts(tool, c, "天气渲染跳过 ") for c in cities))
    for city, casts in zip(cities, results):
        if casts is None:
            continue
        # 只留行程日期内的预报
        in_window = [c for c in casts if begin <= date.fromisoformat(c.date) <= end] if begin and end else []
        # 出发日超出了预报范围（4 天）时，只能给最近几天的天气。以前这种情况表头还写"出发日期前后（11-14至11-16）"，
        # 下面列的却是今天开始的 3 天，"超出范围"的提示也没出来，等于把今天的天气当成了行程那几天的天气
        casts = in_window or casts[:days if days > 0 else None]
        if not casts:
            continue
        if in_window:
            # 开头这么写
            header = f"出发日期前后（{begin.isoformat()}至{end.isoformat()}）的天气概况如下："
            missing = days - len(casts)
            note = f"（后 {missing} 天超出可预报范围，临近出发再查）" if missing > 0 else ""
        else:
            header = f"未来 {len(casts)} 天天气概况如下："
            # 说明这是近期天气
            note = f"（出发日 {begin.isoformat()} 超出可预报范围，以上是近期天气，临近出发再查）" if begin and end else ""
        rows = [
            # 日期、天气、气温
            f"- {c.date}：白天{c.dayweather}，气温{c.nighttemp}~{c.daytemp}°C" for c in casts
        ]
        parts.append((city, "\n".join([header] + rows + ([note] if note else []))))
    return parts
