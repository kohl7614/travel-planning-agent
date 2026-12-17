"""目的地步的回复怎么拼：天数提醒、模型写的城市介绍、代码查的天气、结尾那句问话

执行器负责查天气、算天数，这里只管"放在哪"。全是纯函数（文字进、文字出），可以单独拿例子测
（tests/test_destination_reply.py）。

以前天气块一律接在回复最后，多城时每座城一个 `### 城市` 标题。模型按提示词也给每座城写了 `### 城市` 介绍，
拼出来就是两遍"### 上海"：前面是介绍，后面是天气，用户要来回对着看。现在天气放进那座城自己的介绍里，
找不到那座城的介绍时才按老办法接在最后
"""
import re

WEATHER_SOURCE = "（数据来源：高德天气）"

# 城市介绍的开头：`### 上海`、`### 1. 上海：魔都`、`**上海**：外滩……`
_NUMBER_PREFIX_RE = re.compile(r"^[\d一二三四五六七八九十]+\s*[.、．)）]\s*")
# 列表项：`- 外滩：……`、`* 豫园`、`1. 南京路`
_LIST_RE = re.compile(r"^\s*(?:[-*·•]|\d+[.、)])\s+")


def split_tail_question(text: str) -> tuple[str, str]:
    """拆出最后一行的问句（"请问是否确认选择…"、"请问是否按…的顺序游玩？"），天气要插在它前面"""
    lines = (text or "").rstrip().splitlines()
    if lines and ("是否确认选择" in lines[-1] or lines[-1].strip().startswith("请问")):
        tail = lines.pop().strip()
        return "\n".join(lines).rstrip(), tail
    return "\n".join(lines).rstrip(), ""


def _section_city(line: str, cities: list[str]) -> str | None:
    """这一行是不是某座城介绍的开头（标题或加粗开头），是就返回城市名"""
    s = line.strip()
    if s.startswith("#"):
        title = s.lstrip("#").strip()
    elif s.startswith("**"):
        title = s[2:]
    else:
        return None
    title = _NUMBER_PREFIX_RE.sub("", title.strip("* ").strip())
    return next((c for c in cities if c and title.startswith(c)), None)


def _section_end(lines: list[str], start: int, stop: int) -> int:
    """一座城的介绍到哪一行为止（天气插在这一行后面）

    - 介绍里有景点列表、列表后面还有别的段落（结尾总结之类）：插在列表后面；
    - 加粗开头、没有列表的一段：到这一段的空行为止；
    - 其他：到下一座城（或下一个标题）之前的最后一行
    """
    region = range(start, stop)
    last = max((k for k in region if lines[k].strip()), default=start)
    lists = [k for k in region if k > start and _LIST_RE.match(lines[k])]
    if lists and lists[-1] < last:
        return lists[-1]
    if not lists and not lines[start].lstrip().startswith("#"):
        k = start
        while k + 1 < stop and lines[k + 1].strip():
            k += 1
        return k
    return last


def merge_city_weather(body: str, blocks: list[tuple[str, str]]) -> str:
    """把每座城的天气放进模型写的那座城的介绍里；介绍里找不到这座城的，接在最后

    blocks：[(城市, 这座城的天气文字)]，按城市顺序。接在最后的那几块，城市不止一座时各加一个 `### 城市` 标题。
    数据来源只写一次，放在最后
    """
    if not blocks:
        return body
    lines = (body or "").splitlines()
    cities = [c for c, _ in blocks]
    starts: dict[str, int] = {}
    boundaries: list[int] = []
    for i, ln in enumerate(lines):
        city = _section_city(ln, cities)
        if city and city not in starts:
            starts[city] = i
        if city or ln.lstrip().startswith("#"):
            boundaries.append(i)

    after: dict[int, str] = {}
    leftover: list[tuple[str, str]] = []
    for city, block in blocks:
        if city not in starts:
            leftover.append((city, block))
            continue
        i = starts[city]
        stop = next((b for b in boundaries if b > i), len(lines))
        after[_section_end(lines, i, stop)] = block

    out: list[str] = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if i in after:
            out += ["", after[i], ""]
    text = "\n".join(out).strip()
    tail = [f"### {c}\n{b}" if len(blocks) > 1 else b for c, b in leftover]
    text = "\n\n".join(p for p in [text, *tail, WEATHER_SOURCE] if p)
    return re.sub(r"\n{3,}", "\n\n", text)


def missing_city_sections(text: str, cities: list[str]) -> list[str]:
    """哪几座城在回复里没有自己的介绍（没有 `### 城市` 或 `**城市**` 开头的一段）"""
    found = {_section_city(ln, cities) for ln in (text or "").splitlines()}
    return [c for c in cities if c not in found]


# 拼目的地回复：提醒语 + 正文加天气 + 最后的问话
def compose_destination_reply(text: str, weather_blocks: list[tuple[str, str]], shortage_note: str = "") -> str:
    """拼出目的地步最终给用户看的回复：天数提醒（有的话）→ 介绍（天气放进各城）→ 结尾问句"""
    body, tail = split_tail_question(text)
    if weather_blocks:
        body = merge_city_weather(body, weather_blocks)
    return "\n\n".join(p for p in (shortage_note.strip(), body.strip(), tail) if p)
