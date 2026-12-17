"""
FastAPI 应用入口
"""
import os
from contextlib import asynccontextmanager
from hmac import compare_digest
from fastapi import FastAPI, HTTPException, Request, status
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
    from app.core.redis_async import close_async_redis, ping_async_redis
    from app.mcp_core.client import MCPClientManager
    from app.core.store import store_lifespan

    app_logger.info("🚀 启动应用...")
    # 登录令牌和地图封面图的签名都靠这个密钥，太短能被暴力试出来，就能伪造任意用户的登录。
    # 本地开发只告警，生产环境不达标直接拒绝启动。
    jwt_too_weak = (
        len(settings.jwt_secret_key) < 32
        or settings.jwt_secret_key == "travel-jwt-secret-change-in-prod"
    )
    if jwt_too_weak:
        jwt_message = (
            "JWT_SECRET_KEY 太短或是默认值（至少 32 位随机字符）。生成一个新的填进 .env："
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
        if settings.is_production:
            raise RuntimeError(jwt_message)
        app_logger.error("🔐 {}", jwt_message)

    if settings.is_production and "*" in settings.cors_origin_list:
        raise RuntimeError("生产环境 CORS_ORIGINS 不能是 *，请填写前端域名")
    if settings.is_production and not settings.metrics_token.strip():
        app_logger.warning("生产环境未配置 METRICS_TOKEN，/metrics 将拒绝访问")

    if settings.cache_backend.strip().lower() == "memory":
        app_logger.info("CACHE_BACKEND=memory：会话锁/缓存使用进程内实现")
    elif await ping_async_redis():
        app_logger.info("Async Redis 已就绪：会话锁/直查状态/候选缓存可跨进程共享")
    else:
        app_logger.warning("Async Redis 不可用：会话锁/缓存降级为进程内实现，多进程下不保证串行")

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
            await close_async_redis()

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
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

# 全局异常处理 + 参数校验（返回 {code,msg,data}）
app.middleware("http")(global_http_middleware)
# 响应包装中间件最后注册，就在最外层，异常处理返回的内容不会再被包一次
app.middleware("http")(wrap_json_middleware)
app.add_exception_handler(RequestValidationError, validation_exception_handler)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """给所有响应加基础安全头；生产环境额外加 HSTS。"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if settings.is_production:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


# 所有接口都挂在 /api/v1 下面
app.include_router(users.router, prefix="/api/v1")
app.include_router(cities.router, prefix="/api/v1")
app.include_router(conversations.router, prefix="/api/v1")
app.include_router(messages.router, prefix="/api/v1")
app.include_router(itinerary_plans.router, prefix="/api/v1")
app.include_router(skills.router, prefix="/api/v1")
app.include_router(maps.router, prefix="/api/v1")


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request):
    """Prometheus 拉取指标；配置了 METRICS_TOKEN 时要求请求头携带 token。"""
    expected = settings.metrics_token.strip()
    if expected:
        provided = request.headers.get("X-Metrics-Token", "")
        if not provided:
            authorization = request.headers.get("Authorization", "")
            if authorization.lower().startswith("bearer "):
                provided = authorization[7:].strip()
        if not provided or not compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="metrics token required",
            )
    elif settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="METRICS_TOKEN 未配置",
        )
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
