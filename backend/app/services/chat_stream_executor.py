"""一轮对话怎么跑：规划类的消息交给 Agent，跑完再做后处理；闲聊直接问模型

同目录下几个文件是从这里拆出去的，各管一件事：
- direct_query.py     直查通道（单独问一趟车、一班飞机，不进状态机）
- weather_reply.py    查天气；目的地推荐那一步的天气
- destination_reply.py 目的地推荐那一步的回复怎么拼（天数提醒、天气放进各城介绍、结尾问句）
- reply_cleaning.py   清理模型回复里漏出来的协议标记和工具痕迹
- itinerary_render.py 用代码把行程和预算表拼成文字

规划类的消息都是"先写完再发"：Agent 跑完一整轮 → 只取模型最后一次说的话 → 做后处理（换成卡片说明、
补天气、换成代码拼的行程）→ 最后再分小段发给前端。发出去的就是最终的样子，不用边发边改
"""

from langchain_core.messages import HumanMessage

from app.core.events import make_event, ROLE_ASSISTANT
from app.core.intent import detect_intent
from app.core.event_stream import EventStream
from app.agents.handoffs.travel_agent import create_travel_agent, get_llm
from app.utils.logger import app_logger
from app.core.metrics import DESTINATION_INTRO, REPLY_CLEANED, WEATHER_BLOCK
# 代码拼行程正文、按字速发送
from app.services.itinerary_render import _INVITE_TAIL, _push_rendered, _render_itinerary_body
from app.services.reply_cleaning import _scrub_leak_text, _strip_model_weather
from app.services.direct_query import _query_fallback_text, try_direct_ticket_query
from app.services.weather_reply import _weather_blocks, try_weather_query
from app.services.destination_reply import compose_destination_reply, missing_city_sections

async def _stream_plain(content: str, stream: EventStream) -> str:
    """闲聊：直接问模型，边生成边发，不走规划 Agent"""
    chunks: list[str] = []
    async for chunk in get_llm().astream([HumanMessage(content=content)]):
        if chunk.content:
            chunks.append(chunk.content)
            stream.push(make_event(ROLE_ASSISTANT, chunk.content))
    return "".join(chunks)


def _scrub(raw: str) -> str:
    """清理一次，顺便把删掉了多少字记进日志

    想知道这几条清理规则到底还有没有用，看指标 knowgo_reply_cleaned_total{rule="protocol_leak"}：
    一直是 0，说明模型已经不往正文里漏协议标记了，规则可以删
    """
    out = _scrub_leak_text(raw)
    if out != raw:
        app_logger.warning(f"🧽 清掉模型回复里的协议标记/工具痕迹 {len(raw) - len(out)} 字")
        REPLY_CLEANED.labels("protocol_leak").inc()
    return out


async def _collect_reply(agent, input_data: dict, config: dict) -> str:
    """跑完一整轮 Agent，返回要给用户看的那段话（先不发给前端，等后处理完再一起发）

    一轮里模型往往会被调用好几次：调工具 → 拿到结果 → 再调工具 → …… → 最后一次才是正式回答。
    中间那几次说的多是"我来查一下"，或者把上一次的话换个说法再说一遍，所以只取最后一次有文字的那段
    """
    replies: list[str] = []
    buf: list[str] = []
    async for event in agent.astream_events(input_data, config=config, version="v2"):
        # 工具节点里如果有工具自己调模型（以前的知识库检索会改写问题、给结果排序；现在已经删了），
        # 那些字也会冒出来。按节点名跳过工具节点里的模型输出，那不是说给用户听的。现在没有这样的工具，留着当护栏
        if (event.get("metadata") or {}).get("langgraph_node") == "tools":
            continue
        etype = event.get("event")
        if etype == "on_chat_model_stream":
            content = getattr(event.get("data", {}).get("chunk"), "content", None)
            if content:
                buf.append(content)
        elif etype == "on_chat_model_end":
            replies.append("".join(buf))
            buf.clear()
    if buf:
        replies.append("".join(buf))
    # 记下调了几次、每次多少字，排查"模型没说话"时看
    app_logger.info(f"🧩 本轮模型调用 {len(replies)} 次，各次字数：{[len(r) for r in replies]}")
    # 从最后一次往前找，清理完还有字的那一段就是回复。结果和"每段都清理一遍再取最后一段"一样，
    # 但中间那几段用户看不到，不再清理、不再计数：以前它们也记进 knowgo_reply_cleaned_total，
    # 指标偏高，判断"这条规则还有没有用"时会被误导
    for raw in reversed(replies):
        text = _scrub(raw).strip() if raw.strip() else ""
        if text:
            return text
    return ""


def _zero_leg_guard(vals: dict) -> tuple[bool, str]:
    """是不是本地游玩（出发城市就是目的地，一段城际交通都没有）

    返回 (是不是, 出发城市)。出发城市或目的地没填，或者有城际交通，返回 (False, 出发城市)
    """
    from app.core.trip_schedule import _split_cities, _expected_legs
    dep = str(((vals.get("user_requirement") or {}).get("departure_city")) or "").strip()
    if not dep or not _split_cities(vals.get("selected_destination") or ""):
        return False, dep
    return (not _expected_legs(vals)), dep


# submit_itinerary_body_tool 提交成功时，返回的话里有这几个字（"✅ 已接收 3 天行程结构"）。
# 看到它就说明这一轮交了新行程，要用代码把行程和预算表拼出来
_BODY_READY_MARK = "天行程结构"


_ACCOMMODATION_STEP = "accommodation_planning"

_TRANSPORT_STEP = "transport_planning"

# 交通卡片三种方式各自的固定说法：(自动代选成功时的开头, 代选没选全时的说明, 卡片一班都没查到时的说明, 可以改成哪两种)
_CARD_TEXTS = {
    "train": ("已按「耗时 + 价格 + 出发时段」为您选定各段高铁",
              "有行程段暂时没有可自动选定的高铁班次（12306 未返回结果或已无余票）",
              # 全部查不到时说的话，以及能改成什么
              "实时高铁班次暂时查询不到（12306 数据源本次未返回余票）", "「改航班」/「改自驾」"),
    "flight": ("已按「票价 + 飞行时间 + 出发时段」为您选定各段航班",
               "有航段暂时没有查到可自动选定的航班（航班数据源未返回结果）",
               "实时航班暂时查询不到（航班数据源本次未返回结果）", "「改高铁」/「改自驾」"),
    "driving": ("已按高德默认策略为您确认各段自驾路线",
                "有自驾路段暂时没有查到路线（高德数据源未返回结果）",
                # 全部查不到，以及能改成什么
                "实时自驾路线暂时查询不到（高德数据源本次未返回结果）", "「改高铁」/「改航班」"),
}


# 目的地步的后处理：删模型写的天气，再放代码查的天气
async def _finish_destination_reply(text: str, vals: dict, turn_step: str | None, content: str) -> str:
    """目的地步的后处理：查天气、算天数，交给 destination_reply 拼成最终回复"""
    from app.core.trip_schedule import _split_cities, day_floor, day_shortage_text
    req = vals.get("user_requirement") or {}
    # 优先用选定的目的地，没选就用需求里的
    cities = _split_cities(str(vals.get("selected_destination") or req.get("destination") or ""))
    followup = turn_step == "destination_recommendation"

    stripped = _strip_model_weather(text)
    if stripped != text:
        app_logger.warning("⚠️ 已剔除模型自写的天气句子/占位语（改由代码渲染）")
        REPLY_CLEANED.labels("model_weather").inc()

    # 天数提醒：只在进入这一步那一轮写（追问轮再写一遍就成了每句话都在催）
    note = ""
    days = int(req.get("travel_days") or 0)
    play, need = day_floor(str(req.get("departure_city") or ""), "、".join(cities))
    if need and days < need and not followup:
        note = day_shortage_text(len(play), need, days)
        # 记一条
        app_logger.info(f"📏 多城天数不够：{play} 至少 {need} 天，当前 {days} 天，已在回复开头提醒")

    # 多城、手动确认、进入轮：每座城都该有一段 `### 城市` 介绍。缺了只记下来（代码没法替模型写介绍），
    # 看指标 knowgo_destination_intro_total{result="missing"} 有没有在涨
    if len(cities) > 1 and not followup and not vals.get("auto_confirm"):
        missing = missing_city_sections(stripped, cities)
        DESTINATION_INTRO.labels("missing" if missing else "complete").inc()
        if missing:
            # 只记日志，代码不替模型编介绍
            app_logger.warning(f"⚠️ 目的地步回复缺少城市介绍：{missing}（模型这一轮没写，代码不补写）")

    asks_weather = bool(detect_intent(content).weather_object)
    blocks: list[tuple[str, str]] = []
    if followup and not asks_weather and stripped.strip():
        # 不用再加天气，第一次进来已经写过
        app_logger.info(f"⏭️ 目的地步追问轮、没问天气：不追加天气块（{cities} 已在进入轮渲染过）")
    else:
        blocks = await _weather_blocks(cities, str(req.get("departure_date") or ""), days)
        # 记指标，分进入轮和追问轮
        WEATHER_BLOCK.labels("followup" if followup else "entry", "rendered" if blocks else "empty").inc()
        if blocks:
            # 记一条
            app_logger.info(f"✅ 天气已由代码渲染（{[c for c, _ in blocks]} / 行程 {days} 天，放进各城介绍）")
        else:
            app_logger.warning(f"⚠️ 代码渲染天气为空（城市={cities}，不追加、不编造）")

    out = compose_destination_reply(stripped, blocks, note)
    if not out.strip():
        # 给一句固定说明，不让用户对着空白
        out = "实时天气暂时没有查到，为避免给您不准确的信息，这里先不写具体气温，建议出发前再看一下当地天气预报。"
        # 记一条
        app_logger.warning("⚠️ 目的地步回复为空（模型只写了天气、天气又没查到），改用固定说明")
    return out


async def execute_turn(
        # 用户、会话、这句话、要不要规划、事件流
        user_id: str, conversation_id: str, content: str, planning: bool, stream: EventStream,
        form: dict | None = None,
) -> tuple[str, str | None, bool, list | None]:
    """跑一轮：规划类的消息交给 Agent，闲聊直接问模型

    返回 (回复全文, 状态机现在在哪一步, 这一轮有没有交新行程, 逐日行程)：
    - 第三项为 True 时，上一层会重新生成"行程清单"
    - 逐日行程是状态里的 itinerary_body，生成清单时用
    - 闲聊不进状态机，后三项是 None / False / None
    """
    if planning:
        agent = await create_travel_agent()
        # trip_form 每一轮都写（没带就是 None）：只在提交表单的那一轮有值，不会被后面的轮次误用
        input_data = {"messages": [HumanMessage(content=content)], "user_id": user_id, "trip_form": form}
        # 一轮里工具会来回调很多次，LangGraph 默认的 25 步上限不够用
        config = {"configurable": {"thread_id": conversation_id}, "recursion_limit": 60}
        try:
            pre_snap = await agent.aget_state(config)
            # 新会话还没有 current_step，中间件会当成需求收集步，这里也一样看
            turn_step = (pre_snap.values or {}).get("current_step") or "requirement_collection"
        except Exception:
            turn_step = None

        # 目的地步里用户点名换城市：先由代码把需求里的目的地改好（天气、天数下限、提示词都按它），
        # 放在改天数前面："想去石家庄，改成 3 天"要按新目的地算天数下限
        from app.services.destination_wish_service import DestinationResult, apply_destination_wish
        # 先处理换目的地：Agent 跑之前由代码改状态
        _dest = await apply_destination_wish(agent, config, pre_snap.values or {}, content) \
            if turn_step else DestinationResult()
        if _dest.wrote:
            pre_snap = await agent.aget_state(config)
        if _dest.ask:
            # 过了目的地步以后用户提到新城市、没说加还是换：代码问一句就结束这一轮，不让模型跑。
            # 以前模型会让用户"从头来"，或者把原来的行程原样再交一遍
            await _push_rendered(stream, _dest.ask)
            return _dest.ask, turn_step, False, None

        # 用户说要改天数：先由代码改好状态（过了交通步的回到交通步重新查），再让 Agent 跑。
        # 写了状态就重新取一次快照，免得下面改交通方式时拿旧的需求把新天数盖回去
        from app.services.days_change_service import apply_days_change
        # 再处理改天数，要按新目的地算下限
        _days_note, _days_changed = await apply_days_change(agent, config, pre_snap.values or {}, content) \
            if turn_step else ("", False)
        if _days_changed:
            pre_snap = await agent.aget_state(config)

        # 用户在交通步说"改坐飞机"之类的：先改好状态再让 Agent 跑，这样这一轮查的就是新方式
        _switch_note = ""
        if turn_step == _TRANSPORT_STEP:
            from app.services.transport_switch_service import apply_transport_switch
            # 用户说"改坐飞机"就先改状态，这一轮才查航班
            _switched = await apply_transport_switch(agent, config, pre_snap.values or {}, content)
            if _switched:
                _switch_note = f"好的，已按您的要求把交通方式改为「{_switched}」。"

        text = await _collect_reply(agent, input_data, config)

        # 跑完这一轮，看看状态机现在什么样
        try:
            snap = await agent.aget_state(config)
            state_step = (snap.values or {}).get("current_step")
        except Exception:
            app_logger.warning("读取状态机 current_step 失败，本轮禁止生成行程清单")
            state_step = None
            # 后面好几处直接读 snap.values，给个空的，免得再报一个变量不存在的错
            from types import SimpleNamespace
            snap = SimpleNamespace(values={})

        # 这一轮的消息（最近一条用户消息之后的）
        tail: list = []
        for m in reversed((snap.values or {}).get("messages") or []):
            if getattr(m, "type", None) == "human":
                break
            tail.append(m)
        # 这一轮有没有成功交新行程
        itinerary_ready = any(
            # 工具回话里带"已接收 N 天行程结构"，就算行程好了
            getattr(m, "type", None) == "tool" and _BODY_READY_MARK in str(getattr(m, "content", ""))
            for m in tail
        )
        body = (snap.values or {}).get("itinerary_body") or None

        # 后处理 1：本地游玩没有城际交通，直接跳到住宿步
        _zero_leg, _dep0 = _zero_leg_guard(snap.values or {})
        _zero_note = ""
        if state_step == _TRANSPORT_STEP and _zero_leg:
            from app.capabilities.train_multi_segment.train_flow import advance_zero_leg
            if await advance_zero_leg(conversation_id):
                _zero_note = (f"出发地与目的地同为{_dep0}，本次为本地游玩，无需城际交通段，"
                              "直接为您安排住宿。")
                text = _zero_note
                state_step = _ACCOMMODATION_STEP

        # 后处理 2：住宿卡片（酒店服务挂了的时候，卡片里给的是连锁品牌）
        if state_step == _ACCOMMODATION_STEP:
            from app.capabilities.hotel_multi_segment.hotel_flow import (
                auto_select_hotels,
                build_lead_text,
                emit_hotel_skill_ui,
                hotel_card_mode,
            )
            _hv = snap.values or {}
            if hotel_card_mode(_hv):
                if _hv.get("auto_confirm"):
                    _hp = await auto_select_hotels(conversation_id, _hv)
                    if _hp:
                        text = ("已按您表单中的住宿档位为您选定各站住宿：\n"
                                + "\n".join(f"- {t}" for t in _hp))
                else:
                    _hold, _hst = await emit_hotel_skill_ui(stream, conversation_id, _hv)
                    if _hst == "pushed":
                        text = build_lead_text(_hold)
                    elif _hst == "empty":
                        text = ("⚠️ 各站住宿实时候选暂时查询不到（酒店数据源未返回结果），"
                                "请稍后在对话中重新查询。")
            if _zero_note and _zero_note not in text:
                text = f"{_zero_note}\n\n{text}"

        # 后处理 3：目的地这一步。拼法见 destination_reply：
        #   - 多城天数不够：代码算、代码写提醒，放在最前面（以前让模型自己算，它把出发城市也算进去，
        #     4 天说成至少要 6 天，然后整轮只劝用户加天数，城市介绍一句没写）。只在进入这一步那一轮写一次；
        #   - 模型写的气温删掉（只删那一句），代码查高德补上，放进那座城自己的介绍里；
        #   - 追问轮（已经在目的地步，用户又说了一句）：用户问的是天气才补天气，没问就不补；
        #   - 不管哪一轮，回复都不能是空的：删完什么都不剩时照样补天气；天气也查不到就说明一句
        if state_step == "destination_recommendation":
            # 这一轮换了目的地，就按刚进入目的地步处理：补新城市的天气、写天数提醒（不当成追问轮跳过）
            text = await _finish_destination_reply(text, snap.values or {}, None if _dest.entry else turn_step, content)

        # 后处理 4：交通卡片（高铁 / 航班 / 自驾）
        if state_step == _TRANSPORT_STEP:
            _vals = snap.values or {}
            from app.capabilities.train_multi_segment import train_flow as _tf
            from app.capabilities.flight_multi_segment import flight_flow as _ff
            from app.capabilities.driving_multi_segment import driving_flow as _df

            # 有的城市没有机场（比如苏州），航班根本查不了，自动改成高铁
            _fallback_note = ""
            # 要发航班卡片时，先查哪些城市没机场
            _no_air = _ff.flight_unreachable_cities(_vals) if _ff.flight_card_mode(_vals) else []
            if _no_air:
                from app.services.transport_switch_service import switch_transport_mode
                try:
                    _vals = await switch_transport_mode(agent, config, _vals, "train")
                    _fallback_note = (
                        # 原因
                        f"「{'、'.join(_no_air)}」暂无可直达的航班数据（该城市无民用机场或机场码暂未收录），"
                        f"已自动为您改查高铁；如仍希望乘机，可回复「换个目的地」重新挑选。"
                    )
                    app_logger.warning(
                        # 哪些城市没机场
                        f"✈️→🚄 航班结构性不可查（无机场码城市：{_no_air}），已降级为高铁并交由高铁分支接管"
                    )
                except Exception as exc:
                    # 记一条，这一轮还按航班继续
                    app_logger.warning(f"⚠️ 航班降级高铁落库失败（本轮按航班分支继续）：{exc}")

            # 高铁、航班、自驾三种按这个顺序看，只走第一种对上的。三种流程完全一样（自动代选或发卡片），
            # 只是用的包和说的话不同，所以列成一张表，循环里只写一份流程
            for _mode, _is_card, _auto, _emit, _lead in (
                    # 高铁：判断、代选、推卡、卡片上那句话，四个函数
                    ("train", _tf.multi_leg_train, _tf.auto_select_train_legs, _tf.emit_train_skill_ui, _tf.build_lead_text),
                    # 航班：同样四个函数
                    ("flight", _ff.flight_card_mode, _ff.auto_select_flights, _ff.emit_flight_skill_ui, _ff.build_lead_text),
                    # 自驾：同样四个函数
                    ("driving", _df.driving_card_mode, _df.auto_select_driving, _df.emit_driving_skill_ui,
                     _df.build_lead_text)):
                if not _is_card(_vals):
                    continue
                _done_head, _gap_note, _empty_note, _switch_to = _CARD_TEXTS[_mode]
                if _vals.get("auto_confirm"):
                    _picked = await _auto(conversation_id, _vals)
                    if _picked:
                        text = f"{_done_head}：\n" + "\n".join(f"- {t}" for t in _picked)
                        state_step = _ACCOMMODATION_STEP
                    else:
                        # 没选全（有一段没查到，或者那段都没票）就不往下走。模型这一步手里没有查询工具，
                        # 它写的话没有依据，换成一句老实的说明
                        text = (f"⚠️ {_gap_note}，本轮先不确认交通。您可以稍后发送「重新查询」，"
                                f"或直接回复{_switch_to}，我会按新的交通方式重新查询。")
                else:
                    _payload, _st = await _emit(stream, conversation_id, _vals)
                    if _st == "pushed":
                        text = _lead(_payload)
                    elif _st == "empty":
                        text = (f"⚠️ {_empty_note}。您可以稍后发送「重新查询」，"
                                f"或直接回复{_switch_to}，我会立即按新的交通方式为您查询。")
                break
            # 前面改过交通方式的话，在开头说一声
            for _note in (_fallback_note, _switch_note):
                if _note and _note not in text:
                    text = f"{_note}\n\n{text}" if text.strip() else _note

        # 后处理 5：这一轮交了新行程，用代码把行程和预算表拼成文字，模型自己写的话丢掉
        if itinerary_ready:
            try:
                vals = snap.values or {}
            except Exception:
                vals = {}
            rendered = _render_itinerary_body(
                vals.get("itinerary_body") or [],
                vals.get("budget") or {},
                vals.get("user_requirement") or {},
                vals.get("selected_transport_legs") or [],
                vals.get("selected_hotels") or [],
                leg_prices=vals.get("leg_prices") or {},
            )
            if rendered:
                rendered_text = rendered + _INVITE_TAIL
                prefix = text.strip()
                _req = vals.get("user_requirement") or {}
                _lead = (f"已按 {int(_req.get('travel_days') or 0)} 天行程生成如下安排："
                         if _req.get("travel_days") else "")
                text = f"{_lead}\n\n{rendered_text}" if _lead else rendered_text
                if prefix:
                    # 记下丢了多少字，排查时知道它说没说
                    app_logger.warning(f"⚠️ 行程正文分支丢弃模型旁白 {len(prefix)} 字（正文仅由代码渲染）")
                state_step = "budget_summarization"
                app_logger.info(
                    f"✅ 行程正文已由代码渲染（{len(rendered_text)} 字），引导语由代码生成"
                    f"（共 {len(text)} 字）"
                )

        # 行程步跑完，既没交上行程、也没有一句话（模型给的工具参数坏了，中间件重调一次还是坏的）：
        # 以前什么都不发，用户只看到"正在规划"就没下文了。现在照实说，下一句话中间件会再让模型交一次
        if not text.strip() and not itinerary_ready and state_step == "itinerary_generation":
            # 模型参数坏了什么都没交，不能让用户干等
            text = "⚠️ 这次行程没有生成成功（模型交上来的行程数据格式有误）。请回复「重新生成行程」，我再生成一次。"
            # 记一条
            app_logger.warning("⚠️ 行程步本轮没交上行程、也没有回复文字，已提示用户重新生成")

        # 改天数的说明放在最前面（代码写的，不让模型自己说）。用户提过、但路线上没有的城市被拦下了，也要说一声
        from app.tools.itinerary_tools import off_route_note
        # 交了行程才查有没有路线外的城市
        _route_note = off_route_note((snap.values or {}).get("messages")) if itinerary_ready else ""
        for _note in (_route_note, _days_note, _dest.note):
            if _note and _note not in text:
                text = f"{_note}\n\n{text}" if text.strip() else _note

        # 后处理都做完了才知道最终要说什么，这时再分小段发给前端
        if text.strip():
            await _push_rendered(stream, text)
        return text, state_step, itinerary_ready, body

    # 闲聊：问天气、问车票的不交给模型瞎答，走代码查
    _intent = detect_intent(content)
    if _intent.weather_object:
        _wx = await try_weather_query(content, stream, intent=_intent)
        app_logger.info(f"[weather] 闲聊通道改推代码直查天气：{content[:30]}")
        return _wx, None, False, None
    if _intent.transport_object:
        _wx = await try_direct_ticket_query(content, stream)
        if _wx:
            app_logger.info(f"[fallback] 闲聊通道改推确定性直查结果：{content[:30]}")
            return _wx, None, False, None
        _reply = _query_fallback_text(content, _intent)
        stream.push(make_event(ROLE_ASSISTANT, _reply))
        return _reply, None, False, None
    return await _stream_plain(content, stream), None, False, None
