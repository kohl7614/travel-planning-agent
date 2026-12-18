"""
配置管理模块
用 pydantic-settings 读 .env 并做类型校验
"""
import os
from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（这个文件所在的 app/ 的上一级）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Settings(BaseSettings):
    """应用全局配置"""

    # ============== 应用基础 ==============
    app_env: str = Field(default="development", alias="APP_ENV")
    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    app_port: int = Field(default=8000, alias="APP_PORT")
    debug: bool = Field(default=False, alias="DEBUG")
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="CORS_ORIGINS",
    )

    # ============== JWT ==============
    jwt_secret_key: str = Field(
        default="travel-jwt-secret-change-in-prod",
        alias="JWT_SECRET_KEY"
    )
    metrics_token: str = Field(default="", alias="METRICS_TOKEN")

    # ============== LLM ==============
    dashscope_api_key: str = Field(alias="DASHSCOPE_API_KEY")
    qwen_model_name: str = Field(default="qwen-max", alias="QWEN_MODEL_NAME")
    qwen_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1",
        alias="QWEN_BASE_URL"
    )
    qwen_temperature: float = 0.7
    qwen_max_tokens: int = 8000

    # ============== LangSmith ==============
    langsmith_api_key: str = Field(default="", alias="LANGSMITH_API_KEY")
    langsmith_project: str = Field(default="travel-planner-dev", alias="LANGSMITH_PROJECT")
    langsmith_tracing: bool = Field(default=False, alias="LANGSMITH_TRACING")
    langsmith_endpoint: str = Field(
        default="https://api.smith.langchain.com",
        alias="LANGSMITH_ENDPOINT"
    )

    # ============== 数据库 ==============
    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(alias="POSTGRES_DB")
    postgres_user: str = Field(alias="POSTGRES_USER")
    postgres_password: str = Field(alias="POSTGRES_PASSWORD")

    redis_host: str = Field(default="localhost", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_db: int = Field(default=0, alias="REDIS_DB")
    redis_password: str = Field(default="", alias="REDIS_PASSWORD")
    cache_backend: str = Field(default="redis", alias="CACHE_BACKEND")
    conversation_lock_ttl_seconds: int = Field(default=1800, alias="CONVERSATION_LOCK_TTL_SECONDS")
    conversation_lock_wait_seconds: int = Field(
        default=30, alias="CONVERSATION_LOCK_WAIT_SECONDS"
    )
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    message_rate_limit_per_minute: int = Field(default=30, alias="MESSAGE_RATE_LIMIT_PER_MINUTE")
    card_submit_rate_limit_per_minute: int = Field(default=60, alias="CARD_SUBMIT_RATE_LIMIT_PER_MINUTE")
    auth_rate_limit_per_minute: int = Field(default=20, alias="AUTH_RATE_LIMIT_PER_MINUTE")

    # ============== 外部服务 ==============
    amap_api_key: str = Field(default="", alias="AMAP_API_KEY")
    # 高德每个接口每秒最多发几个请求。个人开发者额度不高，具体多少在高德控制台的流量限制里看；
    # 超了高德会返回 10021 CUQPS_HAS_EXCEEDED_THE_LIMIT。行程清单补坐标、补路线按这个数排队发
    amap_qps: float = Field(default=3.0, alias="AMAP_QPS")
    # 浏览器访问后端用的地址，比如 https://travel.example.com（末尾不带 /）。
    # 行程清单的地图封面图指向后端的 /api/v1/maps/static，由后端带着 key 去取，key 不出后端。
    # 不填就写相对路径：前后端同域、或者前端开发服务器把 /api 代理到后端时能用
    public_base_url: str = Field(default="", alias="PUBLIC_BASE_URL")
    # 规划类回复（行程、预算、卡片说明）是整段算好再发的，这两个决定发多快：每秒约多少字、再长的正文最多发几秒。
    # 前端自己做了打字效果的话，RENDER_CHARS_PER_SECOND 填 0（一次发完）
    render_chars_per_second: float = Field(default=80.0, alias="RENDER_CHARS_PER_SECOND")
    render_max_seconds: float = Field(default=20.0, alias="RENDER_MAX_SECONDS")
    tavily_api_key: str = Field(default="", alias="TAVILY_API_KEY")
    qq_map_key: str = Field(default="", alias="QQ_MAP_KEY")

    deepseek_api_key: str = Field(default="", alias="DEEP_SEEK_API_KEY")
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com",
        alias="DEEPSEEK_BASE_URL"
    )
    deepseek_model_name: str = Field(
        default="deepseek-v4-flash",
        alias="DEEPSEEK_MODEL_NAME"
    )

    # pydantic-settings 的元配置
    model_config = SettingsConfigDict(
        env_file=os.path.join(BASE_DIR, ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

    @property
    def database_url(self) -> str:
        """生成 PostgreSQL 连接字符串"""
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        """生成 Redis 连接字符串"""
        if self.redis_password:
            return (
                f"redis://:{self.redis_password}"
                f"@{self.redis_host}:{self.redis_port}/{self.redis_db}"
            )
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """获取配置单例（用 lru_cache 保证进程内只创建一次）"""
    return Settings()


# 全局配置对象，其他模块直接 from app.config import settings 使用
settings = get_settings()
