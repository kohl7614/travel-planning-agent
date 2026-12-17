"""会话相关的业务逻辑：/api/v1/conversations 接口和对话服务都用这里，只有这一份实现"""
import uuid
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.conversation import Conversation


# 新建会话
async def create_conversation(db: AsyncSession, user_id: UUID, title: str = "新对话") -> Conversation:
    """新建一个会话，存进数据库"""
    conv = Conversation(user_id=user_id, title=title, status="active")
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


async def list_conversations(db: AsyncSession, user_id: UUID) -> list[Conversation]:
    """这个用户的会话列表：去掉软删除的，按更新时间从新到旧"""
    result = await db.execute(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .where(Conversation.status != "deleted")
        .order_by(Conversation.updated_at.desc())
    )
    return list(result.scalars().all())


# 按 id 查会话，同时核对是不是这个用户的
async def get_owned_conversation(db: AsyncSession, session_id: str, user_id: UUID) -> Conversation | None:
    """按前端传的会话 id（字符串）查这个用户的会话；id 格式不对或者不存在都返回 None"""
    try:
        conv_id = uuid.UUID(session_id)
    except ValueError:
        return None
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conv_id, Conversation.user_id == user_id
        )
    )
    return result.scalar_one_or_none()
