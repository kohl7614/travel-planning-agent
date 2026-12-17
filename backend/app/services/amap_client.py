"""后端直接调高德 Web 服务的统一入口：限频率、被限流就重发、记指标

行程清单补坐标（place/text）、补路线（direction/driving）、地图封面（staticmap）都走这里。
天气和自驾路线走的是 MCP，不经过这里。

高德按"账号 × 接口"限每秒请求数（QPS），超了返回 infocode 10021 CUQPS_HAS_EXCEEDED_THE_LIMIT，
超出的请求直接被拒、不排队。所以一个接口一个闸门，两次请求的发起时间至少隔 1/AMAP_QPS 秒。

已知限制：闸门在进程内存里。服务现在是单进程跑的（app/run.py），够用；
以后开多进程或多实例，要把闸门挪到 Redis，不然各进程各算各的，加起来还是会超
"""
import asyncio

import httpx

from app.config import settings
from app.core.metrics import AMAP_REQUESTS
from app.utils.logger import app_logger

# 这几个都是"请求太频繁"：10021 账号×接口、10020 key×接口、10019 接口总量、10014/10015 服务端、10004 每分钟
_QPS_CODES = {"10004", "10014", "10015", "10019", "10020", "10021"}


class RateGate:
    """一个接口一个闸门：前后两次请求的发起时间至少隔 1/qps 秒（限的是频率，不是同时几个）"""

    def __init__(self, qps: float) -> None:
        """qps 是每秒最多发几次；锁和事件循环等第一次用时再建"""
        self._interval = 1.0 / max(float(qps or 0), 0.1)
        self._loop = None
        self._lock: asyncio.Lock | None = None
        self._next = 0.0

    async def wait(self) -> None:
        """轮到自己才返回：离上一次发起不到 1/qps 秒就先睡一会儿"""
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._lock, self._next = loop, asyncio.Lock(), 0.0
        async with self._lock:
            delay = self._next - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next = loop.time() + self._interval


_GATES: dict[str, RateGate] = {}


def _gate(api: str) -> RateGate:
    """这个接口的闸门，第一次用时按 AMAP_QPS 建一个"""
    if api not in _GATES:
        _GATES[api] = RateGate(settings.amap_qps)
    return _GATES[api]


def _parse(resp: httpx.Response) -> tuple[dict | None, str]:
    """(JSON 内容, infocode)；返回的是图片时两个都是空的"""
    if "json" not in resp.headers.get("content-type", ""):
        return None, ""
    try:
        data = resp.json()
    except Exception:
        return None, ""
    return data, str(data.get("infocode") or "")


async def _send(client: httpx.AsyncClient, api: str, url: str, params: dict,
                retries: int) -> httpx.Response | None:
    """过闸门发请求；被限流就等一会儿重发同一个请求。网络出错、重发几次还被限流都返回 None"""
    info = ""
    for attempt in range(retries + 1):
        await _gate(api).wait()
        try:
            resp = await client.get(url, params={**params, "key": settings.amap_api_key})
        except Exception as exc:
            AMAP_REQUESTS.labels(api, "error").inc()
            app_logger.warning(f"高德请求失败：{api} {type(exc).__name__}")
            return None
        data, info = _parse(resp)
        if info not in _QPS_CODES:
            ok = data is None or str(data.get("status")) == "1"
            AMAP_REQUESTS.labels(api, "ok" if ok else "rejected").inc()
            if not ok:
                app_logger.warning(f"高德拒绝请求：{api} -> {info} {data.get('info')}")
            return resp
        AMAP_REQUESTS.labels(api, "throttled").inc()
        if attempt < retries:
            await asyncio.sleep(0.5 * (attempt + 1))
    # 重发完还被拒，记一条
    app_logger.warning(f"高德限流，重发 {retries} 次仍被拒：{api} {params.get('keywords') or ''} -> {info}")
    return None


async def get_json(client: httpx.AsyncClient, api: str, url: str, params: dict,
                   retries: int = 2) -> dict | None:
    """调一个返回 JSON 的接口。拿不到（网络错、一直被限流）返回 None；高德拒绝的照样返回，调用方看 status"""
    resp = await _send(client, api, url, params, retries)
    if resp is None:
        return None
    data, _ = _parse(resp)
    return data


async def get_image(client: httpx.AsyncClient, api: str, url: str, params: dict,
                    retries: int = 2) -> tuple[bytes, str] | None:
    """调一个返回图片的接口，返回 (图片字节, content-type)；拿到的不是图片就返回 None"""
    resp = await _send(client, api, url, params, retries)
    ctype = resp.headers.get("content-type", "") if resp is not None else ""
    if resp is None or not ctype.startswith("image/"):
        return None
    return resp.content, ctype
