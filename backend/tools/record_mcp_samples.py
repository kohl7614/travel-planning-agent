"""把每个 MCP 工具真实调一次，原样存下返回内容，给解析函数当测试样本

为什么要录：解析函数（app/tools/mcp_parsers.py、hotel_parser.py 等）里有不少"万一格式变了"的兜底分支，
到底哪些真的用得上，要看各家真实返回长什么样。仓库里以前没存过真实样本，所以先录一份。

怎么录的：给每个 MCP 工具套一层"录音"，再直接跑项目里真正在用的查询函数
（高铁、航班、自驾、酒店卡片的 build_*_payload，还有查天气的 _weather_casts）。
所以录下来的参数是项目实际传的参数，录下来的内容就是解析函数实际收到的内容，不是手写的。

跑法（要联网，.env 里要有各服务的 key）：
    uv run python tools/record_mcp_samples.py

跑完会生成 tests/fixtures/mcp_samples/：
    _tools.json           每个工具的名字、说明、参数（可以用来确认票价接口的参数名）
    _summary.json         每个场景解析出了几条结果
    <工具名>/<场景>.json   这次调用的参数和原样返回

录好以后：
    uv run pytest tests/test_mcp_parsers.py -v
会拿这些样本测一遍解析函数
"""
import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "tests" / "fixtures" / "mcp_samples"

if sys.platform == "win32":
    # 和 app/run.py 一样用 Selector 事件循环，MCP 自己会在单独的线程里跑
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _day(n: int) -> str:
    """今天往后第 n 天，写成 YYYY-MM-DD"""
    return (date.today() + timedelta(days=n)).isoformat()


# 现在在跑哪个场景。录下来的样本都记上它，测试时按 expect_data 判断"这次应不应该查到东西"
_scene = {"name": "", "expect_data": True}


def _jsonable(x):
    """能存成 JSON 就原样存，存不了就存它的 repr"""
    try:
        json.dumps(x, ensure_ascii=False)
        return x
    except TypeError:
        return repr(x)


def _schema(tool) -> dict:
    """工具的参数说明（MCP 工具的 args_schema 一般是 JSON Schema 字典）"""
    s = getattr(tool, "args_schema", None)
    if isinstance(s, dict):
        return s
    try:
        return s.model_json_schema()
    except Exception:
        return {"repr": repr(s)}


def _record(tool) -> None:
    """给工具套一层：每次调用都把参数和返回存成一个文件，返回值原样交回去"""
    original = tool.coroutine

    async def recorder(*args, **kwargs):
        """照常调真工具，顺手把这次的参数和返回存成一个文件"""
        result = await original(*args, **kwargs)
        # MCP 工具的协程返回 (content, artifact) 两项，LangChain 交给调用方的是 content，解析函数收到的也是它
        content = result[0] if isinstance(result, tuple) else result
        folder = OUT / tool.name.replace("/", "_")
        folder.mkdir(parents=True, exist_ok=True)
        stem = _scene["name"] or "call"
        path, i = folder / f"{stem}.json", 2
        while path.exists():
            path, i = folder / f"{stem}_{i}.json", i + 1
        path.write_text(json.dumps({
            "scenario": _scene["name"],
            "expect_data": _scene["expect_data"],
            "tool": tool.name,
            "args": _jsonable(kwargs),
            "content": _jsonable(content),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    tool.coroutine = recorder


async def main() -> None:
    """把所有工具套上录音，再按场景跑一遍项目里真正在用的查询函数"""
    from app.mcp_core.client import get_mcp_client
    from app.tools.mcp_tools import get_all_mcp_tools, get_weather_tools
    from app.capabilities.train_multi_segment.train_agent_tool import build_train_multi_segment_payload
    from app.capabilities.flight_multi_segment.flight_agent_tool import build_flight_multi_segment_payload
    from app.capabilities.driving_multi_segment.driving_agent_tool import build_driving_multi_segment_payload
    from app.capabilities.hotel_multi_segment.hotel_agent_tool import build_hotel_multi_segment_payload
    from app.services.weather_reply import _weather_casts

    OUT.mkdir(parents=True, exist_ok=True)
    tools = await get_all_mcp_tools()
    (OUT / "_tools.json").write_text(json.dumps(
        # 名字、说明、参数
        [{"name": t.name, "description": t.description, "args_schema": _schema(t)} for t in tools],
        ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for t in tools:
        if getattr(t, "coroutine", None) is not None:
            _record(t)
    print(f"共 {len(tools)} 个 MCP 工具，已开始录制")

    summary: dict = {}

    async def scene(name: str, expect_data: bool, run, count):
        """跑一个场景，记下解析出了几条"""
        _scene.update(name=name, expect_data=expect_data)
        try:
            summary[name] = {"expect_data": expect_data, "parsed": count(await run())}
        except Exception as e:
            # 记下错误，接着跑别的场景
            summary[name] = {"expect_data": expect_data, "error": f"{type(e).__name__}: {e}"}
        print(f"  {name}: {summary[name]}")

    legs = lambda *pairs: [{"from": a, "to": b, "travel_date": d} for a, b, d in pairs]
    per_seg = lambda key: (lambda p: [len(getattr(s, key) or []) for s in p.segments])

    # 高铁：一段正常的，一段超过 12306 预售期的（看看查不到时返回什么）
    await scene("train_normal", True,
                # 查高铁，两段
                lambda: build_train_multi_segment_payload(legs(("北京", "上海", _day(7)), ("上海", "北京", _day(9)))),
                per_seg("train_list"))
    await scene("train_beyond_presale", False,
                lambda: build_train_multi_segment_payload(legs(("北京", "上海", _day(40)))),
                per_seg("train_list"))
    # 航班：会同时调时刻表和票价两个接口
    await scene("flight_normal", True,
                # 查航班，两段
                lambda: build_flight_multi_segment_payload(legs(("北京", "上海", _day(7)), ("上海", "成都", _day(9)))),
                per_seg("flight_list"))
    # 自驾
    await scene("driving_normal", True,
                # 查自驾
                lambda: build_driving_multi_segment_payload(legs(("北京", "天津", _day(7)))),
                lambda p: [bool(s.ok) for s in p.segments])
    # 酒店：经济型和星级各一次（星级会多带一个星级筛选参数）
    await scene("hotel_economy", True,
                lambda: build_hotel_multi_segment_payload([{
                    "city": "上海", "checkInDate": _day(7), "checkOutDate": _day(9),
                    "guestCount": 2, "priceLevel": "经济型"}]),
                # 看模式和候选数
                lambda p: [(s.mode, len(s.hotel_list), len(s.brand_list)) for s in p.segments])
    await scene("hotel_star", True,
                lambda: build_hotel_multi_segment_payload([{
                    "city": "杭州", "checkInDate": _day(7), "checkOutDate": _day(8),
                    "guestCount": 1, "priceLevel": "星级酒店"}]),
                # 看模式和候选数
                lambda p: [(s.mode, len(s.hotel_list), len(s.brand_list)) for s in p.segments])
    # 天气：一个正常城市，一个不存在的城市
    weather = (await get_weather_tools() or [None])[0]
    if weather is not None:
        # 查正常的城市
        await scene("weather_normal", True, lambda: _weather_casts(weather, "上海", "[采样] "),
                    lambda casts: None if casts is None else len(casts))
        # 查不存在的城市，期望查不到
        await scene("weather_unknown_city", False, lambda: _weather_casts(weather, "不存在市", "[采样] "),
                    lambda casts: None if casts is None else len(casts))

    # 写场景汇总
    (OUT / "_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    await (await get_mcp_client()).close()
    print(f"\n录好了：{OUT}")
    print("把整个 mcp_samples 文件夹打包发回来就行。这里只录了调用参数和返回内容，")
    print("API key 在连接地址和请求头里，不会录进去；发之前也可以打开看一眼")


if __name__ == "__main__":
    asyncio.run(main())
