"""模型工厂：项目里要用聊天模型的地方都从这里拿
- get_qwen_llm(): 主对话模型（千问）
- get_deepseek_llm(): 辅助模型（压缩长回复；行程清单已经不用它提炼了）
"""
from langchain_openai import ChatOpenAI
from app.config import settings


def get_qwen_llm(streaming: bool = True) -> ChatOpenAI:
    """
    获取千问模型（兼容 OpenAI 接口协议）

    参数：
    - streaming: 是否启用流式输出。对话 Agent 建议开；离线 JSON 提炼建议关。

    返回：
    - 已配置好 base_url / api_key / temperature 的 ChatOpenAI 实例
    """
    return ChatOpenAI(
        model=settings.qwen_model_name,
        base_url=settings.qwen_base_url,
        api_key=settings.dashscope_api_key,
        temperature=settings.qwen_temperature,
        max_tokens=settings.qwen_max_tokens,
        streaming=streaming,
    )


def get_deepseek_llm() -> ChatOpenAI:
    """
    获取 DeepSeek 模型（压缩长回复、离线提炼 JSON 用）
    温度设 0.3，追求稳定输出而非创造性。
    """
    return ChatOpenAI(
        model=settings.deepseek_model_name,
        base_url=settings.deepseek_base_url,
        api_key=settings.deepseek_api_key,
        temperature=0.3,
        streaming=False,
    )
