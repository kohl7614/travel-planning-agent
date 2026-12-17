"""把长回复压缩成一段摘要（用 DeepSeek）

压缩后的摘要存在 Message.content（会话列表预览用），全文存在 extra_info.original（前端显示详情用）
"""
from app.utils.llm_factory import get_deepseek_llm

_COMPRESS_PROMPT = (
    "将以下行程规划内容压缩为 300 字以内的中文摘要，"
    "保留行程天数安排与核心亮点，直接输出摘要正文：\n\n"
)

# 超过这个长度才压缩，短的直接存原文
COMPRESS_THRESHOLD = 2000


async def compress_content(full_text: str) -> str:
    """压缩长文为摘要"""
    res = await get_deepseek_llm().ainvoke(_COMPRESS_PROMPT + full_text)
    return res.content
