"""消息接口：发消息、拉历史消息

路径直接挂在 /api/v1/messages 下面（不写成 conversations/{id}/messages 那种嵌套）：
- POST /api/v1/messages  请求体 {conversation_id, content} → 返回 SSE 流
- GET  /api/v1/messages?conversation_id=xxx → {conversation, messages}

普通响应由 wrap_json_middleware 包成 {code,msg,data}；SSE 是 text/event-stream，不会被包
"""
import json
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.base import get_db
from app.models.user import User
from app.models.message import Message
from app.schemas.message import MessageSendRequest
from app.api.dependencies import get_current_user
from app.services.chat_contract_service import run_chat_turn
from app.config import settings
from app.core.rate_limit import enforce_rate_limit
from app.services.conversation_service import get_owned_conversation

router = APIRouter(prefix="/messages", tags=["消息"])

# SSE 的响应头：把各层缓冲都关掉，保证一个字一个字地推
_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _sse(event: dict) -> str:
    """一条事件 → 一帧 SSE（去掉值是 None 的字段）"""
    # 值是 None 的字段去掉：大部分帧的 code 都是 None，没必要给前端发 "code": null
    frame = {k: v for k, v in event.items() if v is not None}
    # 一帧 SSE = "data: " + JSON + 两个换行；少一个换行，前端会一直等
    return f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"


async def _sse_from_stream(stream):
    """消费一轮事件流；客户端断开/提前结束就取消后台生成。"""
    try:
        async for event in stream:
            yield _sse(event)
    finally:
        stream.cancel()


@router.post("")
async def send_message(
        req: MessageSendRequest,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """发消息：JWT 放在标准的 Authorization 头里（前端用 fetch，不是原生 EventSource），返回 SSE 流"""
    await enforce_rate_limit(f"message:{user.id}", settings.message_rate_limit_per_minute)
    conv = await get_owned_conversation(db, req.conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    async def event_generator():
        # run_chat_turn 马上返回事件流（活在后台跑），这里马上就能开始读
        stream = await run_chat_turn(str(user.id), req.conversation_id, req.content,
                                     form=req.form.model_dump() if req.form else None)
        async for chunk in _sse_from_stream(stream):
            # 每 yield 一帧，StreamingResponse 就马上写给浏览器
            yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS
    )

@router.get("")
async def list_messages(
        conversation_id: str = Query(..., min_length=1, description="会话 id"),
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """拉历史消息：{conversation, messages}（回复的全文、行程清单、卡片都存在 message.extra_info 里）"""
    conv = await get_owned_conversation(db, conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at)
    )
    messages = result.scalars().all()
    return {"conversation": conv.to_dict(), "messages": [m.to_dict() for m in messages]}
