"""聊天里那几张卡片（高铁、住宿、航班、自驾）的提交接口

- POST /api/v1/skills/train_multi_segment/submit   提交多段高铁的选择
- POST /api/v1/skills/hotel_multi_segment/submit   提交多段住宿的选择
- POST /api/v1/skills/flight_multi_segment/submit  提交多段航班的选择
- POST /api/v1/skills/driving_multi_segment/submit 确认多段自驾路线

每个接口做的事都一样：检查提交的内容 → 写进状态机、往下走一步 → 用 SSE 接着跑下一步。

为什么单独开接口：卡片是"把几段一次选完、一次提交"，走的是单独的 HTTP 请求，不是一条聊天消息。

为什么返回 SSE 而不是 JSON：只改状态不往下跑的话，流程就停住了。卡片发出去时，原来那条 SSE 早就结束了，
前端只会把卡片收起来，没有人去跑住宿那一步（用户选完高铁就没下文了）。
所以提交成功后，拼一句"用户消息"交给 run_chat_turn 接着跑，事件流原样发回前端，
前端用原来的那套处理就能显示住宿、行程这些后续内容
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.api.v1.messages import _SSE_HEADERS, _sse, _sse_from_stream
from app.core.events import ROLE_ASSISTANT, ROLE_DONE, ROLE_ERROR, make_event
from app.core.session_lock import ConversationLockTimeout
from app.models.base import async_session_maker, get_db
from app.models.user import User
from app.services.chat_contract_service import (
    conversation_lock,
    mark_skill_ui_submitted,
    run_chat_turn,
)
from app.config import settings
from app.core.rate_limit import enforce_rate_limit
from app.services.conversation_service import get_owned_conversation
from app.capabilities.driving_multi_segment.driving_flow import apply_driving_selection
from app.capabilities.driving_multi_segment.driving_skill_schema import (
    DRIVING_MULTI_SEGMENT_SKILL,
    DrivingSubmitPayload,
    DrivingSubmitResult,
)
from app.capabilities.flight_multi_segment.flight_flow import apply_flight_selection
from app.capabilities.flight_multi_segment.flight_skill_schema import (
    FLIGHT_MULTI_SEGMENT_SKILL,
    FlightSubmitPayload,
    FlightSubmitResult,
)
from app.capabilities.hotel_multi_segment.hotel_flow import apply_hotel_selection
from app.capabilities.hotel_multi_segment.hotel_skill_schema import (
    HOTEL_MULTI_SEGMENT_SKILL,
    HotelMultiSegmentSubmitPayload,
    HotelMultiSegmentSubmitResult,
)
from app.capabilities.train_multi_segment.train_flow import apply_train_selection
from app.capabilities.train_multi_segment.train_skill_schema import (
    TRAIN_MULTI_SEGMENT_SKILL,
    TrainSubmitPayload,
    TrainSubmitResult,
)
from app.utils.logger import app_logger

router = APIRouter(prefix="/skills", tags=["Agent Skill"])

class TrainSubmitRequest(BaseModel):
    """高铁卡片提交的内容：会话 id + 卡片上选好的结果"""

    # 会话 id，不能是空的
    conversation_id: str = Field(min_length=1, description="会话 id（= LangGraph thread_id）")
    payload: TrainSubmitPayload = Field(description="前端 onSubmit 抛出的选择结果")


class HotelSubmitRequest(BaseModel):
    """住宿卡片提交的内容：会话 id + 卡片上选好的结果"""

    # 会话 id，不能是空的
    conversation_id: str = Field(min_length=1, description="会话 id（= LangGraph thread_id）")
    # 用户在卡片上选的内容
    payload: HotelMultiSegmentSubmitPayload = Field(description="前端 onSubmit 抛出的选择结果")


class FlightSubmitRequest(BaseModel):
    """航班卡片提交的内容：会话 id + 卡片上选好的结果"""

    # 会话 id，不能是空的
    conversation_id: str = Field(min_length=1, description="会话 id（= LangGraph thread_id）")
    payload: FlightSubmitPayload = Field(description="前端 onSubmit 抛出的选择结果")


class DrivingSubmitRequest(BaseModel):
    """自驾卡片提交的内容：会话 id + 卡片上确认的结果"""

    # 会话 id，不能是空的
    conversation_id: str = Field(min_length=1, description="会话 id（= LangGraph thread_id）")
    payload: DrivingSubmitPayload = Field(description="前端 onSubmit 抛出的确认结果")


def _resume_content(result: TrainSubmitResult) -> str:
    """接着跑住宿步时拼的那句"用户消息"：告诉模型车次已经定了"""
    legs = "；".join(result.texts) if result.texts else f"{len(result.accepted)} 段车次"
    return f"我已按卡片选定全部车次：{legs}。请继续为我推荐住宿，并推进后续行程安排。"


def _hotel_resume_content(result: HotelMultiSegmentSubmitResult) -> str:
    """接着跑行程步时拼的那句"用户消息"

    餐饮偏好表单上必填，提交住宿时已经写进状态了，所以住宿是最后一项要用户自己选的。
    这句话一定要说"直接生成行程报告"，不能说"请继续为我安排餐饮"：
    模型会顺着去讲餐饮（甚至学着住宿卡片的口气），结果行程一个字都没出来
    """
    stays = "；".join(result.texts) if result.texts else f"{len(result.accepted)} 站住宿"
    # 住宿是最后一项，请模型直接生成行程
    return f"我已按卡片选定全部住宿：{stays}。住宿是最后一项待确认内容，请直接为我生成完整行程报告。"


def _flight_resume_content(result: FlightSubmitResult) -> str:
    """接着跑住宿步时拼的那句"用户消息"：告诉模型航班已经定了"""
    legs = "；".join(result.texts) if result.texts else f"{len(result.accepted)} 段航班"
    return f"我已按卡片选定全部航班：{legs}。请继续为我推荐住宿，并推进后续行程安排。"


def _driving_resume_content(result: DrivingSubmitResult) -> str:
    """接着跑住宿步时拼的那句"用户消息"：告诉模型自驾路线已经确认了"""
    legs = "；".join(result.texts) if result.texts else f"{len(result.accepted)} 段自驾"
    return f"我已确认全部自驾路线：{legs}。请继续为我推荐住宿，并推进后续行程安排。"


def _confirmed_content(label: str, texts: list[str]) -> str:
    """提交成功后，马上把用户选的内容列出来（代码拼的，每种卡片格式一样）

    用户要求选完以后能在对话里看到自己选了哪趟车、哪家酒店，然后再继续下一步，所以这一条要在接着跑之前发。
    内容是按真实候选查回来的，不是模型写的；没有内容时也至少回一句确认，不能空着
    """
    if not texts:
        return f"✅ 已确认您选择的{label}。\n"
    items = "\n".join(f"{index}. {text}" for index, text in enumerate(texts, 1))
    return f"✅ 已确认您选择的{label}：\n{items}\n"

@router.post("/train_multi_segment/submit")
async def submit_train_multi_segment(
        req: TrainSubmitRequest,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """提交多段高铁：检查内容（不检查换乘时间）→ 写进状态机 → 接着跑住宿步"""
    conv = await get_owned_conversation(db, req.conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    await enforce_rate_limit(f"card:{user.id}", settings.card_submit_rate_limit_per_minute)

    async def event_generator():
        # 1. 检查提交的内容，记下选了什么，状态机往前走
        try:
            async with conversation_lock(req.conversation_id):
                result = await apply_train_selection(req.conversation_id, req.payload)
        except ConversationLockTimeout:
            yield _sse(make_event(ROLE_ERROR, "当前会话正在处理中，请稍后再试"))
            yield _sse(make_event(ROLE_DONE, "finish", code=409))
            return
        if not result.ok:
            # 提交的内容不对：在流里说一声（前端显示成一条回复，卡片还开着，用户可以重选）
            yield _sse(make_event(ROLE_ERROR, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=400))
            return
        if getattr(result, "already_applied", False):
            yield _sse(make_event(ROLE_ASSISTANT, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=200))
            return
        # 2. 记下卡片已经提交了（切走再回来还是已提交的样子）
        async with async_session_maker() as session:
            await mark_skill_ui_submitted(
                session, req.conversation_id, TRAIN_MULTI_SEGMENT_SKILL, req.payload
            )
        app_logger.info(f"🚄 卡片提交成功，SSE 续跑后续步骤：已确认 {len(result.texts)} 段")
        # 3. 先在对话里把用户选的车次列出来，用户能看到自己选了什么
        yield _sse(make_event(ROLE_ASSISTANT, _confirmed_content("车次（按行程段顺序）", result.texts)))
        # 4. 接着跑下一步：拼一句"用户消息"，加上下面三个参数，走和普通发消息一样的流程
        stream = await run_chat_turn(
            str(user.id), req.conversation_id, _resume_content(result),
            force_planning=True,
            persist_user=False,
            resume_stage="accommodation_planning",
        )
        async for chunk in _sse_from_stream(stream):
            yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS
    )


@router.post("/hotel_multi_segment/submit")
async def submit_hotel_multi_segment(
        req: HotelSubmitRequest,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """提交多段住宿：检查内容（不检查日期）→ 写进状态机 → 接着跑行程步"""
    conv = await get_owned_conversation(db, req.conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    await enforce_rate_limit(f"card:{user.id}", settings.card_submit_rate_limit_per_minute)

    async def event_generator():
        try:
            async with conversation_lock(req.conversation_id):
                result = await apply_hotel_selection(req.conversation_id, req.payload)
        except ConversationLockTimeout:
            yield _sse(make_event(ROLE_ERROR, "当前会话正在处理中，请稍后再试"))
            yield _sse(make_event(ROLE_DONE, "finish", code=409))
            return
        if not result.ok:
            # 提交的内容不对：在流里说一声（前端显示成一条回复，卡片还开着，用户可以重选）
            yield _sse(make_event(ROLE_ERROR, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=400))
            return
        if getattr(result, "already_applied", False):
            yield _sse(make_event(ROLE_ASSISTANT, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=200))
            return
        # 把"已提交、选了什么"记到卡片所在的消息里，切走再回来卡片还是已提交的样子
        async with async_session_maker() as session:
            await mark_skill_ui_submitted(
                session, req.conversation_id, HOTEL_MULTI_SEGMENT_SKILL, req.payload
            )
        # 记一条
        app_logger.info(f"🏨 住宿卡片提交成功，SSE 续跑后续步骤：已确认 {len(result.texts)} 站")
        # 先在对话里把用户选的住宿列出来（门店或品牌，按站的顺序），再接着跑下一步
        yield _sse(make_event(ROLE_ASSISTANT, _confirmed_content("住宿（按行程站顺序）", result.texts)))
        stream = await run_chat_turn(
            str(user.id), req.conversation_id, _hotel_resume_content(result),
            force_planning=True,
            persist_user=False,
            # 开头那句话按状态机实际走到的那一步来写（住宿已确认，正在生成行程报告）
            resume_stage=result.next_step or None,
        )
        async for chunk in _sse_from_stream(stream):
            yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS
    )


@router.post("/flight_multi_segment/submit")
async def submit_flight_multi_segment(
        req: FlightSubmitRequest,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """提交多段航班：检查内容（不检查航班时间）→ 写进状态机 → 接着跑住宿步"""
    conv = await get_owned_conversation(db, req.conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    await enforce_rate_limit(f"card:{user.id}", settings.card_submit_rate_limit_per_minute)

    async def event_generator():
        try:
            async with conversation_lock(req.conversation_id):
                result = await apply_flight_selection(req.conversation_id, req.payload)
        except ConversationLockTimeout:
            yield _sse(make_event(ROLE_ERROR, "当前会话正在处理中，请稍后再试"))
            yield _sse(make_event(ROLE_DONE, "finish", code=409))
            return
        if not result.ok:
            # 提交的内容不对：在流里说一声（前端显示成一条回复，卡片还开着，用户可以重选）
            yield _sse(make_event(ROLE_ERROR, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=400))
            return
        if getattr(result, "already_applied", False):
            yield _sse(make_event(ROLE_ASSISTANT, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=200))
            return
        # 把"已提交、选了什么"记到卡片所在的消息里，切走再回来卡片还是已提交的样子
        async with async_session_maker() as session:
            await mark_skill_ui_submitted(
                session, req.conversation_id, FLIGHT_MULTI_SEGMENT_SKILL, req.payload
            )
        # 记一条
        app_logger.info(f"✈️ 航班卡片提交成功，SSE 续跑后续步骤：已确认 {len(result.texts)} 段")
        # 先在对话里把用户选的航班列出来（按段的顺序），再接着跑下一步
        yield _sse(make_event(ROLE_ASSISTANT, _confirmed_content("航班（按行程段顺序）", result.texts)))
        stream = await run_chat_turn(
            str(user.id), req.conversation_id, _flight_resume_content(result),
            force_planning=True,
            persist_user=False,
            resume_stage="accommodation_planning",
        )
        async for chunk in _sse_from_stream(stream):
            yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS
    )


@router.post("/driving_multi_segment/submit")
async def submit_driving_multi_segment(
        req: DrivingSubmitRequest,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    """确认多段自驾：检查内容（不检查时间和路线）→ 写进状态机 → 接着跑住宿步"""
    conv = await get_owned_conversation(db, req.conversation_id, user.id)
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    await enforce_rate_limit(f"card:{user.id}", settings.card_submit_rate_limit_per_minute)

    async def event_generator():
        try:
            async with conversation_lock(req.conversation_id):
                result = await apply_driving_selection(req.conversation_id, req.payload)
        except ConversationLockTimeout:
            yield _sse(make_event(ROLE_ERROR, "当前会话正在处理中，请稍后再试"))
            yield _sse(make_event(ROLE_DONE, "finish", code=409))
            return
        if not result.ok:
            # 提交的内容不对：在流里说一声（前端显示成一条回复，卡片还开着，用户可以重试）
            yield _sse(make_event(ROLE_ERROR, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=400))
            return
        if getattr(result, "already_applied", False):
            yield _sse(make_event(ROLE_ASSISTANT, result.msg))
            yield _sse(make_event(ROLE_DONE, "finish", code=200))
            return
        # 把"已提交、选了什么"记到卡片所在的消息里，切走再回来卡片还是已提交的样子
        async with async_session_maker() as session:
            await mark_skill_ui_submitted(
                session, req.conversation_id, DRIVING_MULTI_SEGMENT_SKILL, req.payload
            )
        # 记一条
        app_logger.info(f"🚗 自驾卡片提交成功，SSE 续跑后续步骤：已确认 {len(result.texts)} 段")
        # 先在对话里把用户确认的自驾路线列出来（按段的顺序），再接着跑下一步
        yield _sse(make_event(ROLE_ASSISTANT, _confirmed_content("自驾路线（按行程段顺序）", result.texts)))
        stream = await run_chat_turn(
            str(user.id), req.conversation_id, _driving_resume_content(result),
            force_planning=True,
            persist_user=False,
            resume_stage="accommodation_planning",
        )
        async for chunk in _sse_from_stream(stream):
            yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream", headers=_SSE_HEADERS
    )
