"""高铁 / 航班 / 自驾三个包共用的固定步骤

三个包走的流程一模一样：查全部段 → 发卡片（或自动代选）→ 检查提交 → 记下选了哪一班 → 进入住宿步。
不一样的只是规则：怎么挑一趟最好、选中的那一班怎么写成文字。
所以这里只放流程里那几步固定动作，规则还写在各包自己的 *_flow.py 里，每个包读起来还是完整的
"""
from typing import Any, Awaitable, Callable, NamedTuple, Optional, Sequence

from app.capabilities.base.common import get_agent_and_state
from app.core.events import ROLE_SKILL_UI, make_event
from app.utils.logger import app_logger

# 交通步之后的几步。提交卡片时状态机已经走到这些步骤，说明这批之前确认过了，直接当成功返回
AFTER_TRANSPORT = {
    "accommodation_planning", "food_planning", "itinerary_generation",
    "budget_summarization",
}


def mode_requested(state: dict, mode: str, words: set[str]) -> bool:
    """表单勾了这种交通方式（中文选项、英文枚举都认），或者状态里已经选定了它"""
    if state.get("selected_transport") == mode:
        return True
    # 取表单勾的交通方式，整理成集合
    picked = {str(v).strip() for v in ((state.get("user_requirement") or {}).get("transport_types") or [])}
    return bool(picked & words)


async def cached_payload(sig_cache, payload_cache, conversation_id: str, sig: str,
                         # build 是真正查询的函数
                         build: Callable[[], Awaitable[Any]], is_complete: Callable[[Any], bool]) -> Any:
    """同一个会话、同一批段只查一次外部接口；查到的结果值不值得缓存，由各包的 is_complete 决定

    命中缓存时，要顺手把结果也写进提交那边用的缓存。不然用户把段从 A 改成 B 又改回 A，
    卡片上显示的是 A 的候选，提交时却拿 B 的候选去核对：要么一直报"不在候选里"，
    要么 option_id 碰巧一样，按 B 的价格记了账
    """
    cached = await sig_cache.get(conversation_id, sig, is_complete=is_complete)
    if cached is not None:
        await payload_cache.store(cached, conversation_id)
        return cached
    payload = await build()
    await sig_cache.store(conversation_id, sig, payload, is_complete=is_complete)
    return payload


def push_card(stream: Any, skill_name: str, payload: Any, log_text: str) -> None:
    """往前端推一张卡片：前端按 skill_name 找到对应组件，把卡片画在聊天里"""
    # 推一帧 skill_ui，by_alias 让 from_ 输出成 from
    stream.push(make_event(ROLE_SKILL_UI, {"skill_name": skill_name, "data": payload.model_dump(by_alias=True)}))
    app_logger.info(log_text)


class Ledger(NamedTuple):
    """每一段选了什么。selections 给行程步用（段 → 车次文字），prices 给预算用（段 → 票价），texts 给人看"""
    selections: dict[str, str]
    prices: dict[str, float]
    texts: list[str]


# 把每段的选择整理成三份记录
def fill_ledger(legs: Sequence[Any], entries: Sequence[Optional[tuple[str, float]]]) -> Ledger:
    """把每一段选的结果整理成 Ledger

    entries[i] 是第 i 段的 (车次文字, 票价)；None 表示这一段没选上，调用方看到段数不够就不往下走。
    票价不大于 0 就不记：没有真实票价的段让预算那边去估，不能当成免费
    """
    selections: dict[str, str] = {}
    prices: dict[str, float] = {}
    texts: list[str] = []
    for leg, entry in zip(legs, entries):
        if entry is None:
            continue
        text, price = entry
        key = f"{leg.from_}→{leg.to}"
        selections[key] = text
        if float(price or 0) > 0:
            prices[key] = float(price)
        texts.append(f"{key} {text}")
    return Ledger(selections, prices, texts)


def chosen_entries(legs: Sequence[Any], cached: Any, submitted: Any,
                   # 取候选列表和格式化的函数
                   options_of: Callable[[Any], list], fmt: Callable[[Any], str], unavailable: str) -> list:
    """拿前端提交的 option_id 去候选里找到对应的那一班，每段给出 fill_ledger 要的 (车次文字, 票价)

    只按 option_id 找，不按车次号：同一段里车次号可能重复（比如 G1308 有到石家庄和到正定机场两趟），
    按车次号取第一条，可能把错的到达站和票价记下来
    """
    by_id = {seg.segment_id: seg for seg in (cached.segments if cached else [])}
    chosen = {item.segment_id: item.option_id for item in submitted.segments}
    entries: list = []
    for index in range(len(legs)):
        sid = f"s{index + 1}"
        seg = by_id.get(sid)
        options = list(options_of(seg)) if seg is not None else []
        opt = next((o for o in options if o.option_id == chosen.get(sid)), None)
        if opt is not None:
            entries.append((fmt(opt), opt.price))
        elif seg is not None and not options:
            entries.append((unavailable, 0))
        else:
            entries.append(None)
    return entries


def step_guard(state: dict, result_cls: Any, payload: Any, noun: str) -> Optional[Any]:
    """提交卡片前先看状态机在哪一步：只有还在交通步才能提交

    已经过了交通步的（前端连点、重复提交），直接当成功返回；在别的步骤就拒绝。返回 None 表示可以提交
    """
    step = str(state.get("current_step") or "")
    if step == "transport_planning":
        return None
    if step in AFTER_TRANSPORT:
        return result_cls(ok=True, code="OK", msg=f"该批{noun}已确认，无需重复提交",
                          accepted=list(payload.segments),
                          texts=list(state.get("selected_transport_legs") or []),
                          already_applied=True)
    return result_cls(ok=False, code="STEP_MISMATCH",
                      # 提示语
                      msg=f"当前流程步骤为 {step or '未知'}，不在交通确认阶段，无法提交{noun}")


# 把选好的交通写进状态，并进入住宿步
async def commit_legs(conversation_id: str, mode: str, ledger: Ledger, agent_config: tuple = ()) -> None:
    """把每段选的结果写进状态，进入住宿步。agent_config 不传就现取一份（自动代选走这条）

    leg_prices 每次整份覆盖：自驾没有票价，写进去的是空字典。用户从高铁、航班改成自驾时，
    上一次的票价必须清掉，不然预算会多出一笔不存在的车票钱
    """
    agent, config = agent_config or (await get_agent_and_state(conversation_id))[:2]
    await agent.aupdate_state(config, {
        "leg_selections": ledger.selections,
        "leg_prices": ledger.prices,
        "selected_transport": mode,
        "selected_transport_legs": ledger.texts,
        "current_step": "accommodation_planning",
    })
