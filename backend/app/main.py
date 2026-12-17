"""
FastAPI 应用入口
"""
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.config import settings
from app.utils.logger import app_logger
from app.api.v1 import conversations, cities, itinerary_plans, maps, messages, users, skills
import app.core.metrics  # noqa: F401  先把指标注册上，/metrics 一启动就列得出全部指标名
from app.core.response import (
    global_http_middleware,
    validation_exception_handler,
    wrap_json_middleware,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    import asyncio

    # 打印一下当前用的事件循环（调试用）
    loop = asyncio.get_running_loop()
    app_logger.info(f"FastAPI 使用的事件循环: {type(loop).__name__}")

    from app.core.checkpointer import checkpointer_lifespan
    from app.mcp_core.client import MCPClientManager
    from app.core.store import store_lifespan

    app_logger.info("🚀 启动应用...")
    # 登录令牌和地图封面图的签名都靠这个密钥，太短能被暴力试出来，就能伪造任意用户的登录。
    # 现在只报错不拦启动，免得本地开发直接起不来；上生产前应改成不达标就拒绝启动
    if len(settings.jwt_secret_key) < 32 or settings.jwt_secret_key == "travel-jwt-secret-change-in-prod":
        app_logger.error(
            # 告诉你怎么生成新密钥
            "🔐 JWT_SECRET_KEY 太短或是默认值（至少 32 位随机字符）。生成一个新的填进 .env："
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )

    async with checkpointer_lifespan():
        app_logger.info("✅ Checkpointer 已就绪")

        # 2. 启动长期记忆 Store
        async with store_lifespan():
            app_logger.info("✅ Store 已就绪")

            # 3. 初始化 MCP
            mcp = await MCPClientManager.get_instance()
            app_logger.info("✅ MCP 服务初始化成功")

            yield

            # --- 关闭：上面的 async with 会按相反顺序自动退出，这里只需要手动关掉 MCP ---

            await mcp.close()
            app_logger.info("MCP 服务已关闭")

        # store_lifespan 在这里自动退出

    # checkpointer_lifespan 在这里自动退出

    app_logger.info("应用已关闭")


app = FastAPI(
    title="LangGraph 旅行规划系统",
    description="企业级多 Agent 旅行规划服务",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 全局异常处理 + 参数校验（返回 {code,msg,data}）
app.middleware("http")(global_http_middleware)
# 响应包装中间件最后注册，就在最外层，异常处理返回的内容不会再被包一次
app.middleware("http")(wrap_json_middleware)
app.add_exception_handler(RequestValidationError, validation_exception_handler)

# 所有接口都挂在 /api/v1 下面
app.include_router(users.router, prefix="/api/v1")
app.include_router(cities.router, prefix="/api/v1")
app.include_router(conversations.router, prefix="/api/v1")
app.include_router(messages.router, prefix="/api/v1")
app.include_router(itinerary_plans.router, prefix="/api/v1")
app.include_router(skills.router, prefix="/api/v1")
app.include_router(maps.router, prefix="/api/v1")


@app.get("/metrics", include_in_schema=False)
async def metrics():
    """Prometheus 拉取指标（不带登录校验，上线时在 Nginx 只放内网访问）"""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


image_folder = os.path.join(os.getcwd(), "image")
os.makedirs(image_folder, exist_ok=True)
app.mount("/image", StaticFiles(directory=image_folder))


@app.get("/")
async def root():
    """健康检查：服务活着就回 healthy，顺手告诉你接口文档在 /docs"""
    return {
        "status": "healthy",
        "service": "LangGraph Travel Planner",
        "version": "1.0.0",
        "docs": "/docs"
    }
