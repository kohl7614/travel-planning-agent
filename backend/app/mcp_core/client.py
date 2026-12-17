"""
MCP 客户端管理器
统一管理所有 MCP 服务连接
"""
import asyncio
import os
import re
import sys
import threading
import time
from typing import Optional, List
from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient
from app.utils.logger import app_logger


load_dotenv()

# 启动时没连上的服务，隔这么多秒补连一次（见 MCPClientManager.get_tools）
_RETRY_FAILED_SECONDS = 60

# 认出错误信息里的 key、token，日志里打码用
_SECRET_IN_TEXT_RE = re.compile(r"(?i)((?:key|token|secret|authorization)[\"']?\s*[=:]\s*[\"']?(?:bearer\s+)?)[^\s&\"',}]+")


def _why(exc: BaseException) -> str:
    """异常写成一句看得出原因的话，给日志用。TaskGroup 的报错只有"unhandled errors in a TaskGroup"，
    真正的原因包在里面，aigohotel-mcp 连不上好几轮都看不出是为什么。报错里可能带着地址，key、token 打码
    """
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return _SECRET_IN_TEXT_RE.sub(r"\1***", f"{type(exc).__name__}: {exc}")


# Windows 下要用两个事件循环：
#   主循环必须是 Selector（psycopg 的异步连接池只认它，Proactor 会被拒绝），
#   可 Selector 在 Windows 上不能开子进程，而 stdio 方式的 MCP 服务就是子进程。
#   所以 MCP 的连接全放在一个单独的 Proactor 线程里跑，调工具时再跨线程调过去
_WIN = sys.platform == "win32"
_mcp_loop: Optional[asyncio.AbstractEventLoop] = None
_mcp_loop_lock = threading.Lock()


def _get_mcp_loop() -> asyncio.AbstractEventLoop:
    """第一次用时创建 MCP 专用的 Proactor 事件循环（放在一个后台线程里一直跑）"""
    global _mcp_loop
    if _WIN and (_mcp_loop is None or _mcp_loop.is_closed()):
        with _mcp_loop_lock:
            if _mcp_loop is None or _mcp_loop.is_closed():
                _mcp_loop = asyncio.ProactorEventLoop()
                threading.Thread(
                    target=_mcp_loop.run_forever, daemon=True, name="mcp-proactor-loop"
                ).start()
    return _mcp_loop


async def _run_on_mcp_loop(coro):
    """把 MCP 相关的协程放到 Proactor 线程上执行；不是 Windows 就直接执行"""
    if not _WIN:
        return await coro
    return await asyncio.wrap_future(
        asyncio.run_coroutine_threadsafe(coro, _get_mcp_loop())
    )

class MCPClientManager:
    """
    MCP 客户端管理器（单例模式）
    """

    _instance: Optional['MCPClientManager'] = None
    _configs: Optional[dict] = None
    _clients: Optional[dict] = None
    _tools: Optional[List] = None
    _lock = asyncio.Lock()

    # 项目根目录（用于 stdio 服务）
    PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../"))

    # 环境变量（追加 PYTHONPATH）
    ENV_VARS = os.environ.copy()
    ENV_VARS["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + ENV_VARS.get("PYTHONPATH", "")

    # 服务器配置
    SERVER_CONFIGS = {
        # ========== 自建服务（stdio） ==========
        "weather": {
            # 用 Python 解释器启动这个 MCP 服务
            "command": "python",
            # -m：按模块的方式运行一个 Python 文件
            # app.mcp_core.servers.weather_server：天气服务的模块路径
            # 对应的文件是 app/mcp_core/servers/weather_server.py
            "args": ["-m", "app.mcp_core.servers.weather_server"],
            # 通信方式
            "transport": "stdio",
            # 环境变量
            "env": ENV_VARS,
        },
        "search": {
            "command": "python",
            "args": ["-m", "app.mcp_core.servers.search_server"],
            "transport": "stdio",
            "env": ENV_VARS,
        },

        # ========== 外部服务（HTTP） ==========
        "amap": {
            "url": f"https://mcp.amap.com/mcp?key={os.getenv('AMAP_API_KEY', '')}",
            "transport": "http",
        },
        # 以前用的 modelscope 托管地址已经不能用了（initialize 一律返回 400），改成用官方 npm 包、stdio 方式启动
        "12306-mcp": {
            # Windows 下 npx 其实是 npx.cmd，要通过 cmd /c 启动，不然子进程起不来；
            # macOS / Linux 没有 cmd，直接用 npx 启动
            "command": "cmd" if _WIN else "npx",
            "args": ["/c", "npx", "-y", "12306-mcp"] if _WIN else ["-y", "12306-mcp"],
            "transport": "stdio",
        },
        "VariFlight-Aviation": {
            # key 放在地址里
            "url": f"https://ai.variflight.com/servers/aviation/mcp/?api_key={os.getenv('VARIFLIGHT_API_KEY', '')}",
            "transport": "streamable_http",
        },
        "aigohotel-mcp": {
            "url": "https://mcp.aigohotel.com/mcp",
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {os.getenv('AIGOHOTEL_MCP_API')}",
                "Content-Type": "application/json"
           }
        },
        # 百炼联网搜索
        "bailian-websearch": {
            "url": "https://dashscope.aliyuncs.com/api/v1/mcps/WebSearch/mcp",
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {os.getenv('DASHSCOPE_API_KEY', '')}",
            },
        }
    }

    @classmethod
    async def get_instance(cls, servers: List[str] = None) -> 'MCPClientManager':
        """获取单例实例"""
        if cls._instance is None:
            async with cls._lock:
                if cls._instance is None:
                    instance = cls()
                    await instance.initialize(servers=servers)
                    cls._instance = instance
        return cls._instance

    @classmethod
    def reset_instance(cls):
        """重置单例（用于测试）"""
        cls._instance = None

    async def _load_tools(self) -> List:
        """每个 MCP 服务单独加载：一个服务挂了只跳过它自己，不影响别的

        以前一个 MultiServerMCPClient 把 9 个连接放在同一个 TaskGroup 里，
        任何一个远程服务抖一下（偶尔 ConnectError），所有连接一起报废。
        现在每个服务一个客户端，用 gather 一起加载，失败的服务记日志、返回空列表
        """
        async def load_one(name: str, client: MultiServerMCPClient) -> List:
            # 失败了自动再试一次：远程 MCP 握手会因为网络抖动偶尔失败
            # （aigohotel-mcp 碰到过连续两次启动失败，单独连又能连上），重试一次基本就好了
            for attempt in (1, 2):
                try:
                    return await _run_on_mcp_loop(client.get_tools())
                except Exception as e:
                    if attempt == 1:
                        # 记一条，key 已打码
                        app_logger.warning(f"⚠️ MCP 服务 {name} 加载失败，2 秒后重试: {_why(e)}")
                        await asyncio.sleep(2)
                    else:
                        # 记一条
                        app_logger.warning(f"⚠️ MCP 服务 {name} 重试仍失败（本轮跳过）: {_why(e)}")
                        return []

        clients = {n: MultiServerMCPClient({n: cfg}) for n, cfg in self._configs.items()}
        results = await asyncio.gather(*(load_one(n, c) for n, c in clients.items()))
        self._clients = clients
        # 记下没连上的服务，get_tools 隔一阵只补连它们
        self._failed = {n for n, r in zip(clients, results) if not r}
        self._failed_at = time.monotonic()
        tools = [t for group in results for t in group]
        if not tools:
            raise RuntimeError("所有 MCP 服务均不可用")
        app_logger.info(f"✅ MCP 工具隔离加载完成: {len(tools)} 个（"
                        f"{sum(1 for r in results if r)}/{len(clients)} 服务在线）")
        return tools

    async def initialize(self, servers: List[str] = None):
        """
        初始化 MCP 客户端

        Args:
            servers: 要启用的服务列表，默认启用所有
        """
        if getattr(self, "_configs", None) is not None:
            app_logger.warning("⚠️ MCP 客户端已初始化，跳过")
            return

        # 默认启用所有服务
        servers = servers or list(self.SERVER_CONFIGS.keys())
        configs = {k: v for k, v in self.SERVER_CONFIGS.items() if k in servers}

        app_logger.info(f"初始化 MCP: {list(configs.keys())}")
        self._configs = configs

        # 提前把工具加载好：在 Proactor 线程上建立连接（stdio 子进程要在那里开），每个服务单独加载
        try:
            self._tools = self._wrap_hopping(await self._load_tools())
        except Exception as e:
            app_logger.warning(f"⚠️ 预加载工具失败: {e}")
            self._tools = []

    @staticmethod
    def _wrap_hopping(tools: List):
        """给每个 MCP 工具包一层：调用时跳到 Proactor 线程上去执行（连接是在那个线程上建的）"""
        for t in tools:
            original = getattr(t, "coroutine", None)
            if original is not None:
                async def _hopped(*args, _orig=original, _tool_name=t.name, **kwargs):
                    # 调用失败时不抛异常：远程服务抖动、超时、配额用完时，把失败写成一段"工具结果"交给模型，
                    # 让模型跟用户说一声（比如"酒店信息暂时没查到"），
                    # 免得一个技术报错直接显示在聊天框里，流程也不会断
                    # 顺便记下每次调用的开始和结束时间，
                    # 几个工具的开始时间重叠，就说明它们确实是同时在跑的
                    _t0 = time.perf_counter()
                    app_logger.info(f"⏱️ MCP 工具 {_tool_name} 开始调用")
                    last_exc: Exception = RuntimeError("unknown")
                    # 运行中调用失败（比如几个请求同时打到 HTTP 服务把连接弄坏了），等一会儿再试一次
                    for attempt in (1, 2):
                        try:
                            result = await _run_on_mcp_loop(_orig(*args, **kwargs))
                            suffix = "（第2次重试成功）" if attempt == 2 else ""
                            app_logger.info(
                                # 耗时
                                f"⏱️ MCP 工具 {_tool_name} 调用完成，耗时 {time.perf_counter() - _t0:.2f}s{suffix}"
                            )
                            return result
                        except Exception as e:
                            last_exc = e
                            app_logger.warning(
                                # 第几次、耗了多久
                                f"MCP 工具 {_tool_name} 第 {attempt} 次调用失败（{time.perf_counter() - _t0:.2f}s）: {_why(e)}"
                            )
                            # 服务端明确拒绝的（工具自己报 ToolException，或者 JSON-RPC 说请求、方法、参数不对），
                            # 说明连接本身是好的：同样的参数再试也一样，更不该把所有服务的连接都清掉。
                            # 超时这种 McpError 不算，照样重试、重置
                            _code = getattr(getattr(e, "error", None), "code", None)
                            if (any(c.__name__ == "ToolException" for c in type(e).__mro__)
                                    or _code in (-32600, -32601, -32602)):
                                break
                            if attempt == 1:
                                await asyncio.sleep(1.5)
                    else:
                        # 重试还是失败，说明连接已经坏了：把连接缓存清掉，
                        # 下一轮重新加载工具时会全部重新建立连接（不用重启后端）
                        MCPClientManager.invalidate()
                        app_logger.warning(
                            # 耗时
                            f"MCP 工具 {_tool_name} 重试仍失败（{time.perf_counter() - _t0:.2f}s），已重置连接缓存并降级返回"
                        )
                    # langchain-mcp-adapters 的工具声明了 response_format='content_and_artifact'，
                    # 所以失败时返回的也必须是 (content, artifact) 两项，不然 LangChain 会报
                    # "a two-tuple of the message content and raw tool output is expected"
                    return (
                        (
                            # 告诉模型这次没查到
                            f"【外部服务暂时不可用】{_tool_name} 本次调用失败（{type(last_exc).__name__}）。"
                            # 告诉模型怎么跟用户说
                            f"请向用户说明该信息暂无搜索到，建议稍后重试，或引导用户跳过此步骤继续行程规划；"
                            f"禁止向用户暴露技术报错细节。"
                        ),
                        None,
                    )
                t.coroutine = _hopped
        return tools

    @classmethod
    def invalidate(cls):
        """连接坏了以后自己恢复：运行中调用把连接弄坏了（比如同时请求太多把 HTTP 服务打出 TaskGroup 异常，
        或者服务端断开了连接），就清掉客户端和工具缓存（_configs 留着，表示初始化过）；
        下次 get_tools() 会按配置全部重新连接，不用重启后端
        """
        cls._clients = None
        cls._tools = None
        if cls._instance is not None:
            cls._instance._clients = None
            cls._instance._tools = None
        # 记一条
        app_logger.warning("♻️ MCP 连接缓存已重置（调用重试仍失败），下次获取工具时将重建全部服务连接")

    async def _reload_failed(self) -> None:
        """只补连没连上的那几个服务，连上了就把它们的工具加进缓存；已经在用的连接不动"""
        self._failed_at = time.monotonic()
        for name in sorted(self._failed):
            cfg = (self._configs or {}).get(name)
            if cfg is None:
                self._failed.discard(name)
                continue
            client = MultiServerMCPClient({name: cfg})
            try:
                tools = await _run_on_mcp_loop(client.get_tools())
            except Exception as e:
                # 记一条，下个周期再试
                app_logger.warning(f"⚠️ MCP 服务 {name} 补连仍失败（{_RETRY_FAILED_SECONDS} 秒后再试）: {_why(e)}")
                continue
            if not tools or not self._tools:
                continue
            self._tools = self._tools + self._wrap_hopping(tools)
            if self._clients is not None:
                self._clients[name] = client
            self._failed.discard(name)
            app_logger.info(f"✅ MCP 服务 {name} 补连成功，新增 {len(tools)} 个工具")

    async def close(self):
        """关闭客户端"""
        if getattr(self, "_configs", None) is not None:
            self._configs = None
            self._clients = None
            self._tools = None
            app_logger.info("MCP 客户端已关闭")

    # 对外用的入口（第一次用时才初始化）
    async def get_tools(self) -> List:
        """
        获取所有 MCP 工具

        Returns:
            LangChain 工具列表
        """
        if getattr(self, "_configs", None) is None:
            raise RuntimeError("MCP 客户端未初始化，请先调用 initialize()")

        # 如果已缓存，直接返回。启动时有服务没连上（比如 aigohotel-mcp 握手失败），以前缓存里就一直没有它的工具，
        # 只有重启后端或别的工具把连接弄坏（invalidate）才会再连；现在每隔 _RETRY_FAILED_SECONDS 秒只补连没连上的
        if self._tools:
            # 有没连上的服务
            if getattr(self, "_failed", None) and \
                    time.monotonic() - getattr(self, "_failed_at", 0.0) >= _RETRY_FAILED_SECONDS:
                await self._reload_failed()
            return self._tools

        # 没有缓存就重新获取：同样在 MCP 那个线程上建立连接，并包上跨线程调用（带重试）
        self._tools = self._wrap_hopping(await self._load_tools())
        return self._tools


async def get_mcp_client(servers: List[str] = None) -> MCPClientManager:
    """获取 MCP 客户端管理器实例"""
    return await MCPClientManager.get_instance(servers)
