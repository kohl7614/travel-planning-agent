"""一轮对话从头到尾的总调度：存消息 → 判断意图 → 选一条路跑（直查 / 快速通道 / 状态机）→ 生成行程清单 → 存回复

所有要发给前端的东西都变成事件，推进同一个事件流里，接口层再把它们写成 SSE 发出去
"""
import asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.session_lock import ConversationLockTimeout, conversation_lock
from app.core.events import (
    make_event, ROLE_SKILLS, ROLE_DONE, ROLE_ERROR, ROLE_ITINERARY,
    ROLE_ASSISTANT,
    ROLE_SKILL_UI,
)
from app.core.event_stream import EventStream
from app.core.intent import detect_intent
from app.agents.routers.chat_router import chat_route, RouterResult, SelectedSkill
from app.services.chat_stream_executor import execute_turn
from app.services.direct_query import try_direct_ticket_query
from app.services.itinerary_plan_service import generate_plan, latest_plan_id
from app.services.chat_compress_service import compress_content, COMPRESS_THRESHOLD
from app.services.conversation_service import get_owned_conversation
from app.models.message import Message
from app.models.base import async_session_maker
from app.utils.logger import app_logger
def _hit_auto_confirm(content: str) -> bool:
    """表单里有没有勾“全程交给 AI 自动确认”"""
    return detect_intent(content).auto_confirm


def _router_from_form(form: dict) -> RouterResult:
    """前端提交了规划表单：一定是规划，不用再让模型判断意图（省一次模型调用）

    skills 只是前端状态条上显示的"本轮会用到的技能"，按表单勾的交通方式列出来
    """
    modes = {"train": ("train_query", "高铁查询"), "flight": ("flight_query", "航班查询"),
             "driving": ("map_navigation", "地图导航")}
    # skills 存这 1 项
    skills = [SelectedSkill(skill_name="itinerary_planning", title="行程规划", desc="按表单需求规划行程")]
    for m in form.get("transport_types") or ["train"]:
        if m in modes:
            # 把 新建的 SelectedSkill 加到 skills 末尾
            skills.append(SelectedSkill(skill_name=modes[m][0], title=modes[m][1], desc=f"查询各段{modes[m][1]}"))
    # 把 新建的 SelectedSkill 加到 skills 末尾
    skills.append(SelectedSkill(skill_name="hotel_query", title="酒店住宿", desc="查询各站酒店报价"))
    # 建 RouterResult 对象返回
    return RouterResult(is_itinerary_planning=True, inference_log="[表单] 前端提交了规划表单，直接进入规划",
                        skills=skills)


class _SkillUiRecorder:
    """套在事件流外面，顺手记下这一轮推过的卡片

    卡片只在这一轮的事件里出现，用户刷新页面或者切回这个会话，卡片就没了。
    这里不改推送，只是记一下最近那张卡片，这一轮结束时存进回复消息的 extra_info["skill_ui"]，
    前端拉历史消息时就能把卡片原样画回来
    """

    def __init__(self, inner: EventStream) -> None:
        """inner：真正往前端推的那条事件流"""
        self._inner = inner
        self.skill_ui: dict | None = None

    def push(self, event: dict) -> None:
        """是卡片帧就记一下，然后原样往下推"""
        try:
            # 这几个条件都满足就走这里
            if event.get("role") == ROLE_SKILL_UI and isinstance(event.get("content"), dict):
                # 只记下来，照常往下推
                self.skill_ui = event["content"]
        except Exception:
            pass
        self._inner.push(event)

    def close(self) -> None:
        """收尾交给里面那条流"""
        self._inner.close()

    # push、close、async for 都和 EventStream 一样用，下游不用知道外面套了一层
    def __aiter__(self):
        return self._inner.__aiter__()

async def mark_skill_ui_submitted(
    db: AsyncSession, conversation_id, skill_name: str, payload,
) -> None:
    """用户提交卡片后，把"已经提交了、每段选的是哪个"记到那张卡片所在的消息里

    不记的话，用户切走再切回来，卡片按历史重新画出来又是没选过、还能点的样子。
    这里找到最近一条带同一种卡片的回复消息，把选中的结果写进 extra_info["skill_ui"]["submitted"]，
    前端看到它就把卡片画成已提交、不能再点。只影响显示，出错了只记日志，不影响提交本身
    """
    try:
        raw = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload)
        selections: dict[str, str] = {}
        for seg in raw.get("segments") or []:
            sid = seg.get("segment_id")
            picked = seg.get("option_id") or seg.get("hotel_id") or seg.get("brand_id")
            if sid and picked:
                selections[str(sid)] = str(picked)
        rows = (await db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.role == "assistant")
            .order_by(Message.created_at.desc())
            .limit(10)
        )).scalars().all()
        for msg in rows:
            extra = dict(msg.extra_info or {})
            frame = extra.get("skill_ui")
            if isinstance(frame, dict) and frame.get("skill_name") == skill_name:
                extra["skill_ui"] = {**frame, "submitted": {"selections": selections}}
                msg.extra_info = extra
                await db.commit()
                return
    except Exception:
        app_logger.exception("卡片提交态落库失败（仅影响历史回放，不影响主流程）")


# 正在后台跑的对话任务。事件循环只弱引用任务，自己不留一份的话，任务可能跑到一半就被回收了
_TURN_TASKS: set[asyncio.Task] = set()

async def _run_in_order(conversation_id: str, start, stream: EventStream) -> None:
    """拿到锁再跑。start 是一个返回协程的函数：拿到锁才创建协程，排队时被取消也不会留下一个没跑的协程"""
    try:
        async with conversation_lock(conversation_id):
            await start()
    except ConversationLockTimeout:
        stream.push(make_event(ROLE_ERROR, "当前会话正在处理中，请稍后再试"))
        stream.push(make_event(ROLE_DONE, "finish", code=409))
        stream.close()
    except Exception as exc:
        app_logger.exception("对话任务在拿到锁或启动前失败")
        stream.push(make_event(ROLE_ERROR, "对话服务暂时不可用，请稍后重试"))
        stream.push(make_event(ROLE_DONE, "finish", code=500))
        stream.close()


async def run_chat_turn(
        user_id: str, conversation_id: str, content: str,
        force_planning: bool = False, persist_user: bool = True,
        resume_stage: str | None = None, form: dict | None = None,
) -> EventStream:
    """跑一轮对话：马上返回事件流，真正的活在后台任务里干（调用方要在请求结束前把事件流读完）

    下面三个参数是给卡片提交用的（用户在卡片上选完提交后，要接着往下跑一轮）：
    - force_planning：直接走状态机，不用再判断意图
    - persist_user：不存用户消息（这一轮的"用户消息"是代码拼的，用户没说过这句话，不该出现在聊天记录里）
    - resume_stage：提交后状态机走到了哪一步，开头那句"正在为您……"按它来写，免得说的和实际不一样
    """
    stream = EventStream()
    # 放到后台任务里跑，这样可以边跑边往前端推。
    # 任务对象自己要存一份：被回收的话这一轮就断了，前端永远等不到 done
    task = asyncio.create_task(_run_in_order(conversation_id, lambda: _produce(
        user_id, conversation_id, content, stream,
        force_planning=force_planning, persist_user=persist_user,
        resume_stage=resume_stage, form=form,
    ), stream))
    _TURN_TASKS.add(task)
    task.add_done_callback(_TURN_TASKS.discard)
    stream.attach_task(task)
    return stream

# 卡片提交以后接着跑的那一轮，开头先说的那句话，按状态机现在在哪一步来挑
_RESUME_PENDING_TEXT = {
    "accommodation_planning": "\U0001F684 车次已确认，正在为您规划住宿…\n",
    "food_planning": "住宿已确认，正在为您安排餐饮…\n",
    "itinerary_generation": "住宿已确认，正在为您生成行程报告…\n",
    "budget_summarization": "行程已生成，正在为您汇总预算…\n",
}

async def _produce(
        user_id: str, conversation_id: str, content: str, stream: EventStream,
        force_planning: bool = False, persist_user: bool = True,
        resume_stage: str | None = None, form: dict | None = None,
) -> None:
    """后台回合的入口：自己开数据库 Session，不复用请求级依赖的生命周期。"""
    try:
        async with async_session_maker() as db:
            await _produce_turn(
                db, user_id, conversation_id, content, stream,
                force_planning=force_planning, persist_user=persist_user,
                resume_stage=resume_stage, form=form,
            )
    except Exception:
        app_logger.exception("对话任务启动后台 Session 失败")
        stream.push(make_event(ROLE_ERROR, "对话服务暂时不可用，请稍后重试"))
        stream.push(make_event(ROLE_DONE, "finish", code=500))
        stream.close()


async def _produce_turn(
        # 参数 db、user_id、conversation_id、content、stream
        db: AsyncSession, user_id: str, conversation_id: str, content: str, stream: EventStream,
        force_planning: bool = False, persist_user: bool = True,
        resume_stage: str | None = None, form: dict | None = None,
) -> None:
    """一轮对话真正干活的地方（跑在后台任务里），按下面 1–12 的顺序走；出了错推 error 和 done，最后一定关流"""
    try:
        stream = _SkillUiRecorder(stream)
        # 1. 第一条消息拿来当会话标题
        conv = await get_owned_conversation(db, conversation_id, user_id)
        if conv and conv.title == "新对话" and persist_user:
            conv.title = content[:30]
            await db.commit()

        # 2. 存用户消息
        if persist_user:
            db.add(Message(conversation_id=conversation_id, role="user", content=content))
            await db.commit()

        # 3. 最近 4 条消息给意图判断当上下文
        hist_q = select(Message.role, Message.content).where(
            Message.conversation_id == conversation_id
        ).order_by(Message.created_at.desc()).limit(4)
        hist_rows = (await db.execute(hist_q)).all()
        history = [f"{r.role}: {r.content}" for r in reversed(hist_rows)]

        # 4. 直查优先：明显的单趟车/航班问题不必先花一次 LLM 路由；表单和卡片续跑不走直查
        _auto_quick_hit = bool(form.get("auto_confirm")) if form else _hit_auto_confirm(content)
        _direct_text = None if (force_planning or form) else await try_direct_ticket_query(
            content, stream, conversation_id
        )
        if _direct_text is None and _auto_quick_hit:
            stream.push(make_event(ROLE_ASSISTANT, "✈️ 正在为您规划行程，请稍候…\n"))

        # 5. 直查已经给出结果就不再调用意图路由；提交表单/卡片续跑也直接跳过
        if _direct_text is not None:
            router = RouterResult(
                is_itinerary_planning=False,
                inference_log="[直查] 识别为单趟车次/航班查询，跳过规划路由",
                skills=[],
            )
        elif force_planning:
            router = RouterResult(
                is_itinerary_planning=True,
                inference_log="[卡片提交] 车次已选定，续跑住宿步",
                skills=[],
            )
        elif form:
            router = _router_from_form(form)
        else:
            router = await chat_route(content, history=history)

        # 6. 要做规划的话，先回一句"正在规划"，让用户知道在跑；skills 帧紧跟着推
        if _direct_text is None and router.is_itinerary_planning and not _auto_quick_hit:
            _resume_text = _RESUME_PENDING_TEXT.get(resume_stage or "")
            stream.push(make_event(ROLE_ASSISTANT, _resume_text or (
                "\U0001F684 车次已确认，正在为您规划住宿…\n" if force_planning
                else "\u2708\ufe0f 正在为您规划行程，请稍候…\n"
            )))

        for s in router.skills:
            stream.push(make_event(ROLE_SKILLS, {
                "skill_name": s.skill_name, "title": s.title, "desc": s.desc,
            }))

        # 7. 勾了"全程交给 AI"的表单，看能不能走快速通道
        express_req = None
        express_sync = None
        if _direct_text is None and router.is_itinerary_planning and not force_planning:
            from app.services.express_planning_service import try_express_planning
            express_req = await try_express_planning(user_id, content, stream, form=form)

        # 8. 三选一：直查 / 快速通道 / 状态机
        if _direct_text is not None:
            full_text, state_step, itinerary_ready, body = _direct_text, None, False, None
        elif express_req is not None:
            from app.services.express_planning_service import run_express_planning
            full_text, body, express_sync = await run_express_planning(express_req, stream)
            if full_text is None:
                app_logger.info("[express] 极速模式未接管，回落状态机")
                # 这一轮实际是状态机跑的，状态已经由它写好了。以前这里不清掉，后面的 sync_express_state 照样执行，
                # 把状态改成"预算步 + 空行程 + 快速通道提取的需求"，状态机这一轮的结果被整份盖掉
                express_req = None
                full_text, state_step, itinerary_ready, body = await execute_turn(
                    # 传 user_id、conversation_id，参数 form
                    user_id, conversation_id, content, router.is_itinerary_planning, stream, form=form
                )
            else:
                # 快速通道一次就把行程做完了，和状态机里"交了新行程"是一回事
                state_step, itinerary_ready = "budget_summarization", True
        else:
            # 多城天数不够的提醒不在这里加了：以前只认表单、用户打字说的认不出；而且这时还不知道这一轮
            # 会停在哪一步。现在由执行器在目的地步按状态算（chat_stream_executor 后处理 3）
            full_text, state_step, itinerary_ready, body = await execute_turn(
                # 传 user_id、conversation_id，参数 form
                user_id, conversation_id, content, router.is_itinerary_planning, stream, form=form
            )

        # 9. 行程清单
        # 只有这一轮交了新行程才重新生成：full_text 就是代码刚拼好的行程全文，body 是逐日结构。
        # 以前预算步每一轮都重新生成，用户只是问一句"清单在哪"，也拿模型那句短回复去提炼清单，
        # 清单标题会变成那句话，还白白多调一次 DeepSeek 和一堆高德接口
        plan_id = None
        if router.is_itinerary_planning and itinerary_ready and body:
            stream.push(make_event(ROLE_ITINERARY, {
                "status": "pending", "id": "", "message": "行程清单生成中...",
            }))
            try:
                # 整理成清单存库，拿到清单 id
                plan_id = await generate_plan(db, conversation_id, full_text or "", structure=body)
                stream.push(make_event(ROLE_ITINERARY, {
                    # 这一行放：状态、id、message
                    "status": "success", "id": plan_id, "message": "行程清单已生成，点击查看！",
                }))
            except Exception:
                app_logger.exception("行程清单生成失败")
                stream.push(make_event(ROLE_ITINERARY, {
                    "status": "error", "id": "", "message": "行程清单生成失败",
                }))
        elif router.is_itinerary_planning and state_step == "budget_summarization":
            # 行程没变，就不重新生成了，把上一版清单的按钮再挂一次。
            # 预算步的提示词会让模型说"点对话下方的「查看行程清单」"，按钮得一直在最下面
            plan_id = await latest_plan_id(db, conversation_id)
            if plan_id:
                stream.push(make_event(ROLE_ITINERARY, {
                    # 这一行放：状态、id、message
                    "status": "success", "id": plan_id, "message": "行程清单已生成，点击查看！",
                }))

        # 10. 快速通道跑完，把结果写进状态机，用户后面再改需求就能接着在状态机里聊。
        # 这一步和清单生成成没成功无关：清单失败也要写，不然状态里还是上一轮的旧目的地
        if express_req is not None:
            try:
                from app.services.express_planning_service import sync_express_state
                await sync_express_state(
                    conversation_id, express_req, full_text or "", plan_id, express_sync
                )
            except Exception:
                app_logger.exception("[express] 状态机短期记忆同步失败（不影响本轮回复）")
        # 11. 推 done：前端到这里就结束等待，后面存库慢一点也不拖用户
        stream.push(make_event(ROLE_DONE, "finish", code=200))

        # 12. 存回复。太长的话另存一份压缩版给列表预览用，全文放在 extra_info["original"]
        saved_text = full_text
        if router.is_itinerary_planning and len(full_text) > COMPRESS_THRESHOLD:
            saved_text = await compress_content(full_text)
        extra: dict = {"original": full_text, "inference_steps": router.inference_log}
        if stream.skill_ui:
            extra["skill_ui"] = stream.skill_ui
        if plan_id:
            # 存下清单入口，拉历史时还能点开
            extra["itinerary_plans"] = {"status": "success", "id": plan_id, "message": "行程清单已生成，点击查看！"}
        db.add(Message(
            conversation_id=conversation_id,
            role="assistant",
            content=saved_text,
            extra_info=extra,
        ))
        await db.commit()
    except Exception as e:
        app_logger.exception("对话服务异常")
        stream.push(make_event(ROLE_ERROR, "对话处理失败，请稍后重试"))
        stream.push(make_event(ROLE_DONE, "finish", code=500))
    finally:
        stream.close()
