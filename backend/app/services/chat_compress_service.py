"""把长回复压缩成一段摘要（优先用 DeepSeek，失败时退回截断预览）

压缩后的摘要存在 Message.content（会话列表预览用），全文存在 extra_info.original（前端显示详情用）
"""
from app.utils.llm_factory import get_deepseek_llm
from app.utils.logger import app_logger

_COMPRESS_PROMPT = (
    "将以下行程规划内容压缩为 300 字以内的中文摘要，"
    "保留行程天数安排与核心亮点，直接输出摘要正文：\n\n"
)

# 超过这个长度才压缩，短的直接存原文
COMPRESS_THRESHOLD = 2000


async def compress_content(full_text: str) -> str:
    """压缩长文为摘要"""
    try:
        res = await get_deepseek_llm().ainvoke(_COMPRESS_PROMPT + full_text)
        content = (res.content or "").strip()
        if content:
            return content
    except Exception:
        app_logger.warning("长回复摘要压缩失败，改用截断预览", exc_info=True)
    preview = full_text[:300].strip()
    return preview + ("…" if len(full_text) > 300 else "")
