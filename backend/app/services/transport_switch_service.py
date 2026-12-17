"""交通方式切换：交通步里用户说"改坐飞机""开车去"时，先把状态改好，再让 Agent 跑

只认用户原话；改成哪种、要不要改，判断规则和三个
flow 发卡片时用的是同一套（高铁 > 航班 > 自驾）
"""
import re
from typing import Any, Optional

from app.utils.logger import app_logger

_TRANSPORT_STEP = "transport_planning"

# 交通方式 → 给人看的名字（改交通方式的提示、换成高铁的说明都用它）
MODE_LABELS = {"train": "高铁", "flight": "航班", "driving": "自驾"}

# 口语说法 → 交通方式。和三个 flow 里的表单词表一样，再加上几种口语说法；用命名分组看是哪种方式
_MODE_RE = re.compile(
    r"(?P<train>高铁|动车|火车|铁路)"
    r"|(?P<flight>飞机|航班|机票|乘机|飞过去)"
    r"|(?P<driving>自驾|开车|驾车)"
)

# 否定在前面：否定词后面隔着最多 2 个字就是交通方式（"不坐飞机"）
_NEG_BEFORE = re.compile(
    r"(不坐|不乘|不搭|不要|不想|不用|不选|不订|不买|不开|不走|不考虑|"
    r"别坐|别乘|别订|别选|别开|放弃|取消|拒绝)[^，,。；;！!？?\s]{0,2}$"
)
# 否定在后面：交通方式后面隔着最多 2 个字出现否定（"飞机不坐了"）
_NEG_AFTER = re.compile(
    r"^[^，,。；;！!？?\s]{0,2}(没有|没票|没了|不行|不要|不坐|算了|查不到|订不到|买不到|"
    r"不可用|不方便|不考虑|去不了|到不了|太贵|太慢|太累|太远|取消)"
)

# 卡片提交后，代码拼的那句"用户消息"以这几个字开头，不算用户自己要改交通方式
_SYNTH_PREFIXES = ("我已按卡片", "我已确认全部")


def current_transport_mode(state: dict) -> Optional[str]:
    """现在用的是哪种交通方式，和发卡片时的判断完全一样（高铁 > 航班 > 自驾）

    直接用三个 flow 的 *_mode_requested，保证改之前、改之后的判断都对得上
    """
    from app.capabilities.driving_multi_segment.driving_flow import driving_mode_requested
    from app.capabilities.flight_multi_segment.flight_flow import flight_mode_requested
    from app.capabilities.train_multi_segment.train_flow import train_mode_requested
    if train_mode_requested(state):
        return "train"
    if flight_mode_requested(state):
        return "flight"
    if driving_mode_requested(state):
        return "driving"
    return None


def detect_transport_switch(text: str, current: Optional[str] = None) -> Optional[str]:
    """从用户的话里看出他想改成哪种交通方式（只是判断，不读写任何东西）

    规则：
    - 交通方式前后紧挨着否定词，算"不要这种"；
    - 在"要"的那些里，取最后一个和现在不一样的，作为要改成的；
    - 只是重复了现在的方式、或者根本没提交通方式，返回 None，不改
    """
    text = str(text or "").strip()
    if not text or text.startswith(_SYNTH_PREFIXES):
        return None
    positives: list[str] = []
    for m in _MODE_RE.finditer(text):
        before = text[max(0, m.start() - 6):m.start()]
        after = text[m.end():m.end() + 8]
        if _NEG_BEFORE.search(before) or _NEG_AFTER.search(after):
            continue
        positives.append(m.lastgroup)
    for mode in reversed(positives):
        if mode != current:
            return mode
    return None


async def switch_transport_mode(agent: Any, config: dict, state: dict, target: str) -> dict:
    """把交通方式改成 target（只留这一种），写进状态；返回改完以后的状态

    - transport_types 只放这一种，免得被别的方式的优先级盖过去；
    - 清掉交通步之前选的东西，免得旧方式的结果干扰判断；
    - 只写一次状态，免得几次写入冲突
    """
    from app.tools.rollback_tools import STEP_STATE_FIELDS
    req = dict(state.get("user_requirement") or {})
    req["transport_types"] = [target]
    update: dict = {field: None for field in STEP_STATE_FIELDS.get(_TRANSPORT_STEP, [])}
    update["user_requirement"] = req
    await agent.aupdate_state(config, update)
    return {**state, **update}


# 执行换交通方式，成功返回中文名
async def apply_transport_switch(agent: Any, config: dict, state: dict, content: str) -> Optional[str]:
    """交通步开跑前先看一眼：用户要改交通方式的话，先改好状态，再让 Agent 跑

    返回新方式的中文名，用来开头说一声；不在交通步、没要改、或者写状态失败，返回 None。
    写状态失败只记日志，这一轮照常跑
    """
    if (state or {}).get("current_step") != _TRANSPORT_STEP:
        return None
    current = current_transport_mode(state)
    target = detect_transport_switch(content, current)
    if not target:
        return None
    try:
        await switch_transport_mode(agent, config, state, target)
    except Exception as exc:
        app_logger.warning(f"⚠️ 交通方式改选落库失败（本轮按原方式继续）：{exc}")
        return None
    app_logger.info(
        # 前后的方式和用户原话
        f"🔀 交通步对话内改选：{current or '未指定'} → {target}（用户原话：{str(content)[:40]}）"
    )
    return MODE_LABELS[target]


__all__ = [
    "MODE_LABELS",
    "current_transport_mode",
    "detect_transport_switch",
    "switch_transport_mode",
    "apply_transport_switch",
]
