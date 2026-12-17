"""判断用户这句话想干什么：全项目的意图判断都从这里取。

以前这件事散在好几个文件里，每处一张自己的词表，结果同一个词这边认、那边不认
（比如"高铁"在一处算交通词，在另一处不算）。现在词表只有这一份，要加词就改这里。

这里不用模型，就是查词表：意图只有规划、单点查询、闲聊、调整这几种，
真正难的是后面的状态，不是分类本身。以后真要换成模型，也换这一个文件就行。
"""
import re
from dataclasses import dataclass, field

# ===== 词表：要加词、删词只改这里 =====

# 车票相关的词。"高铁""火车"这种光秃秃的说法也要收，用户平时就是这么说的，不会每次都说"高铁票"
TRAIN_OBJECTS = frozenset({
    "高铁票", "火车票", "车票", "动车票", "城际票", "班次", "车次", "余票", "余座",
    "票价", "出发时刻", "到达时刻", "高铁", "动车", "火车", "列车",
})
FLIGHT_OBJECTS = frozenset({"航班", "机票", "飞机票", "直飞", "班机", "飞机"})
# 天气相关的词。没有这张表的话，"明天福州天气怎么样"会被当成闲聊，交给模型随口编。
# 不带"天气"二字的问法（多少度、冷不冷、要不要带伞）也得收，不然换个说法就漏了。
# 单字"冷、热、雨"不收：会把"冷门景点""热干面""雨季"误判成问天气
WEATHER_OBJECTS = frozenset({
    "天气", "气温", "温度", "降雨", "下雨", "下雪", "台风", "空气质量",
    "多少度", "几度", "冷不冷", "热不热", "冷吗", "热吗", "凉快", "降温", "升温",
    "带伞", "伞", "湿度", "风力", "穿衣", "穿什么", "紫外线", "雾霾", "暴雨",
    "雷阵雨", "晴天", "阴天", "多云", "防晒",
})
# 问天气时顺带还问了别的（"适合去玩吗""有什么推荐"）：命中了才把天气以外的部分交给模型补答。
# 不收单独的"怎么"：「天气怎么样」本身就是最普通的问法
EXTRA_ASK_WORDS = frozenset({
    "适合", "好玩", "值得", "推荐", "要不要", "能不能", "建议",
    "安排", "路线", "门票", "美食", "景点", "必去", "逛街",
    "怎么玩", "怎么走", "怎么去", "怎么安排", "怎么办",
})
QUERY_VERBS = frozenset({"查", "搜", "问", "看看", "有没", "还有", "多少"})
# 出现这些词，说明用户要的是做行程，不是查一趟车
PLANNING_NOISE = frozenset({
    "规划", "行程", "攻略", "预算", "人数", "自由行", "安排", "旅行天数",
    # "玩、旅游"这几个也得收：交通词里有了"高铁"以后，"我想坐高铁去杭州玩，明天的"
    # 既有交通词又有日期词，全靠这几个字把它挡回规划流程
    "玩", "游玩", "怎么玩", "旅游", "旅行",
})
# 相对日期和对应的天数偏移。长的放前面，不然"大后天"会先被"后天"匹配走
DAY_OFFSET = (("大后天", 3), ("后天", 2), ("明天", 1), ("明日", 1), ("今天", 0), ("今日", 0))
DATE_WORDS = frozenset(w for w, _ in DAY_OFFSET)

# 前端表单里"全程交给 AI"那个勾选项的固定文案（比对前先去掉空白）
AUTO_CONFIRM_WORDS = ("全程交给AI自动确认", "无需逐步询问")

# 确认语：整句去掉首尾空白和句末标点后，正好是下面某个词才算。"好的，换成G2吧"不算确认
CONFIRM_WORDS = frozenset({
    "满意", "可以", "确认", "确定", "对的", "对", "是的", "是", "嗯",
    "好的", "好", "好嘞", "行", "中", "没问题", "就这样", "就这个", "OK", "ok", "Ok",
})
CONFIRM_TAIL = "。！!…,.，、"

# 回退意图：phrases 里的说法出现一个就算；pairs 是左边一组词和右边一组词同时出现才算
BACK_INTENT = {
    "destination": {
        "phrases": ("重新选", "重选", "选别的", "选另一个", "选其他",
                    "别的地方", "不想去", "选错了", "换一下"),
        "pairs": (((("换", "改"), ("目的地", "城市", "地方")), ((("不去",), ("了",))))),
    },
    "transport": {
        "phrases": ("重新选", "不坐", "不乘", "换一个", "换一下"),
        "pairs": (((("换", "改", "坐", "乘", "还是"),
                    # 第二组词：交通方式的各种叫法
                    ("交通", "高铁", "动车", "火车", "飞机", "航班", "自驾", "驾车", "车")),)),
    },
    "requirement": {
        "phrases": ("重新规划", "从头", "重新来", "重新开始", "全部重来", "重新选"),
        "pairs": (),
    },
}

def _hit(text: str, words) -> bool:
    """这句话里有没有出现词表里的任意一个词"""
    return any(w in text for w in words)


@dataclass(frozen=True)
class UserIntent:
    """一句话的意图结果。扫一遍就全算好，用的地方直接读字段，不用各自再查词表"""

    text: str
    auto_confirm: bool = False
    is_confirm_reply: bool = False
    train_object: bool = False
    flight_object: bool = False
    weather_object: bool = False
    extra_ask: bool = False
    query_verb: bool = False
    date_word: bool = False
    planning_noise: bool = False
    back: dict = field(default_factory=dict)

    @property
    def transport_object(self) -> bool:
        """提到了车票或航班"""
        return self.train_object or self.flight_object

    @property
    def looks_like_query(self) -> bool:
        """像不像"单独查一趟车/一班飞机"：有交通词，再加上动词或日期词，而且不像在做行程

        直查通道就靠这一条放行。交通词收得比较宽，误判的风险由 planning_noise 兜着：
        "明天坐高铁去上海旅游"里有"旅游"，不会被当成查票
        """
        return (self.transport_object
                and (self.query_verb or self.date_word)
                and not self.planning_noise)

    def wants_back(self, key: str) -> bool:
        """用户有没有说要换 / 改 / 重新选这一项"""
        return bool(self.back.get(key))


def detect_intent(text: str) -> UserIntent:
    """把一句话扫一遍，返回意图结果。纯字符串比对，不调模型"""
    raw = str(text or "")
    flat = "".join(raw.split())
    core = raw.strip().rstrip(CONFIRM_TAIL).rstrip()
    back = {}
    for key, cfg in BACK_INTENT.items():
        # 单独的说法命中就算；不然要"动作词 + 对象词"同时出现
        back[key] = _hit(raw, cfg["phrases"]) or any(
            _hit(raw, left) and _hit(raw, right) for left, right in cfg["pairs"]
        )
    return UserIntent(
        text=raw,
        auto_confirm=_hit(flat, AUTO_CONFIRM_WORDS),
        is_confirm_reply=core in CONFIRM_WORDS,
        train_object=_hit(raw, TRAIN_OBJECTS),
        flight_object=_hit(raw, FLIGHT_OBJECTS),
        query_verb=_hit(raw, QUERY_VERBS),
        weather_object=_hit(raw, WEATHER_OBJECTS),
        extra_ask=_hit(raw, EXTRA_ASK_WORDS),
        date_word=_hit(raw, DATE_WORDS),
        planning_noise=_hit(raw, PLANNING_NOISE),
        back=back,
    )


# ===== 改天数：从用户原话里算出新天数（只认原话，不认模型传的） =====
# _CN_DIGITS 是一个字典
_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_NUM = r"[0-9]{1,2}|[一二两三四五六七八九十]{1,3}"
# "改成5天""多玩一天""缩短两天"。前面紧挨着"第"或别的数字的不算（"第二天""第十二天"是第几天，不是玩几天）
_DAYS_RE = re.compile(rf"(?<![第0-9一二两三四五六七八九十])(多玩|多待|再玩|再加|增加|延长|加|多|少玩|少待|减少|缩短|减|少)?\s*({_NUM})\s*天")
_DAYS_FIELD_RE = re.compile(rf"天数\s*(?:改|调|变)?\s*(?:成|为|到)?\s*({_NUM})")
_MORE_DAYS = ("多玩", "多待", "再玩", "再加", "增加", "延长", "加", "多")
_LESS_DAYS = ("少玩", "少待", "减少", "缩短", "减", "少")
# 只说了"5天"时，要有这些词才算要改（"3天的预算是多少"不算）
_DAYS_CHANGE_WORDS = ("改", "换成", "调整", "调成", "变成", "变为", "只玩", "就行", "就好")


def _cn_number(s: str) -> int | None:
    """"5""五""两""十二""二十" → 整数，认不出返回 None"""
    if s.isdigit():
        return int(s)
    if "十" in s:
        head, _, tail = s.partition("十")
        # 十位没写就是 1（十二），个位没写就是 0（二十）
        tens, ones = (_CN_DIGITS.get(head) if head else 1), (_CN_DIGITS.get(tail) if tail else 0)
        return None if tens is None or ones is None else tens * 10 + ones
    return _CN_DIGITS.get(s) if len(s) == 1 else None


def requested_days(text: str, current: int) -> int | None:
    """用户这句话要把行程改成几天；没说要改返回 None。current 是现在的天数（"多玩一天"要用）

    认三种说法："天数改为 6"；"改成 5 天/只玩 3 天就行"（得有改的意思）；"多玩一天/缩短两天"（在现在的天数上加减）。
    算出来的数不检查合不合法，由调用方按天数下限判断
    """
    raw = str(text or "")
    m = _DAYS_FIELD_RE.search(raw)
    if m:
        return _cn_number(m.group(1))
    hits = [(p or "", _cn_number(n)) for p, n in _DAYS_RE.findall(raw)]
    hits = [(p, n) for p, n in hits if n]
    if not hits:
        return None
    prefix, n = hits[-1]
    if prefix in _MORE_DAYS:
        return current + n if current else None
    if prefix in _LESS_DAYS:
        return current - n if current else None
    return n if _hit(raw, _DAYS_CHANGE_WORDS) else None

# ===== 换目的地：从用户原话里取出点名要去的城市 =====
# DEST_WISH_WORDS 存 （「想去」、「要去」、「改去」、「换去」）
DEST_WISH_WORDS = ("想去", "要去", "改去", "换去", "换成", "改成", "换到", "改到", "就去", "还是去", "那去", "去吧")
# 在原来的目的地上加一座，而不是换掉
DEST_ADD_WORDS = ("也想去", "也去", "再加", "加上", "顺便去", "顺便", "再去",
                  "增加", "加到", "加进", "加入", "都去", "一起去", "也要去", "加一站")
# 换掉原来的目的地
DEST_REPLACE_WORDS = ("换成", "换到", "改成", "改去", "换去", "只去", "换掉", "改掉")
# 城市名后面紧跟这些字，说的是城里的地方（"苏州河""天津站""厦门大学"），不是要去这座城
_PLACE_SUFFIX = set("河路街站桥湾港道之机馆园寺塔楼大")
# 城市名后面是方位再加路（"南京东路""重庆南路"）：那是别的城市里的一条路
_ROAD_AFTER_RE = re.compile(r"^[东西南北中]{1,2}[路街道]")
_NEG_CITY_BEFORE = re.compile(r"(不去|不想去|别去|不要去)$")
_NEG_CITY_AFTER = re.compile(r"^.{0,3}?(不去|不想去|算了|不要了|取消)")
# 代码问了"加进去还是换掉"之后的简短回答。只在确实问过时才认，而且整句就是这些词（"不加了""加个景点"都不算）
_ANSWER_ADD = ("加", "要加", "都要", "都玩", "第一个", "第一种", "前者")
_ANSWER_REPLACE = ("换", "要换", "第二个", "第二种", "后者")
_ANSWER_HEAD_RE = re.compile(r"^(?:那就|那|就|好的|好|行|可以|嗯)[，,、\s]*")
_ANSWER_TAIL_RE = re.compile(r"(?:一下)?[吧呀啊呢哦。！!~～\s]*$")
# "第5天""第十二天"：说的是某一天怎么安排，不是整趟行程去哪
_DAY_REF_RE = re.compile(r"第\s*(?:[0-9]{1,2}|[一二两三四五六七八九十]{1,3})\s*天")


def pending_answer(text: str) -> str:
    """代码问过"加进去还是换掉"之后，这句话是不是简短的回答：返回 add / replace，不是就返回空字符串"""
    s = _ANSWER_TAIL_RE.sub("", _ANSWER_HEAD_RE.sub("", str(text or "").strip()))
    return "add" if s in _ANSWER_ADD else "replace" if s in _ANSWER_REPLACE else ""


def mentions_day(text: str) -> bool:
    """这句话是不是在说某一天（"把第5天改成去石家庄"）"""
    return bool(_DAY_REF_RE.search(str(text or "")))


def named_cities(text: str, departure: str = "") -> list[str]:
    """用户这句话里点名要去的城市，按出现顺序

    说了不去的（"上海就不去了"）、被更长的城市名包含的（"马鞍山"里的"鞍山"）不算；
    出发城市只有说成"从北京出发""北京出发"时才去掉，"想去北京和天津"里的北京是要玩的
    """
    from app.data.cities import CITY_PROVINCE
    raw = str(text or "")
    found = sorted((raw.find(n), n) for n in CITY_PROVINCE if n in raw)
    out: list[str] = []
    for i, n in found:
        # 被更长的城市名包含就跳过，比如"苏州"里的短名
        if any(m != n and n in m and raw.find(m) <= i < raw.find(m) + len(m) for _, m in found):
            continue
        # 后面跟"路、站、河"这些字，说明是地名的一部分，不是城市
        if raw[i + len(n):i + len(n) + 1] in _PLACE_SUFFIX or _ROAD_AFTER_RE.match(raw[i + len(n):i + len(n) + 3]):
            continue
        # 前后带"不去、算了"，说明用户不想去
        if _NEG_CITY_BEFORE.search(raw[max(0, i - 4):i]) or _NEG_CITY_AFTER.search(raw[i + len(n):i + len(n) + 6]):
            continue
        if departure and n == departure and (f"从{n}" in raw or f"{n}出发" in raw):
            continue
        if n not in out:
            out.append(n)
    return out


def wants_new_destination(text: str) -> bool:
    """用户是不是在说要去哪（"想去石家庄""换成厦门""我想换地方了"）；"上海和苏州哪个好"这种比较不算"""
    raw = str(text or "")
    # 命中想去、想加，或者明确要回目的地步，都算
    return _hit(raw, DEST_WISH_WORDS) or _hit(raw, DEST_ADD_WORDS) or detect_intent(raw).wants_back("destination")
