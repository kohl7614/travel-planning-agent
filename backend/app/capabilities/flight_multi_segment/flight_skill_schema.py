"""多段航班卡片的数据结构（skill_name = flight_multi_segment）

字段名和前端一一对应，不能改名：
  查询用的每一段  FlightLeg：{from, to, travel_date}
  发给前端的      FlightMultiSegmentPayload：{skill_name, segments[{segment_id, from, to, date, flight_list[]}]}
  前端提交的      FlightSubmitPayload：{skill_name, segments[{segment_id, option_id, flight_no}]}

航班号不能当唯一标识：同一天同一个航班号可能飞不同的航段、不同的时刻，
所以选中、核对、记录都认 FlightOption.option_id（= 航班号-起飞时刻-到达机场）。

这里只管查航班、拼候选，不逐段确认、不锁票；不检查时间冲突（不比较到达和起飞先后）；
提交时只核对段和航班在不在候选里
"""
from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
)

# 卡片的名字（payload 的第一个字段，前端按它找到对应的组件）
FLIGHT_MULTI_SEGMENT_SKILL = "flight_multi_segment"


class FlightLeg(BaseModel):
    """查询用的一段行程（有几段由行程决定，不写死）"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    # `from` 是 Python 关键字，所以字段名写成 from_，再起个别名 "from"，JSON 里还是 from
    from_: str = Field(alias="from", description="该段出发城市，如 北京")
    to: str = Field(description="该段到达城市，如 上海")
    travel_date: str = Field(
        default="",
        validation_alias=AliasChoices("travel_date", "date"),
        description="该段乘机日期 YYYY-MM-DD；缺省时由代码按行程时序推算后传入",
    )


class FlightOption(BaseModel):
    """发给前端的一班航班（flight_list 里的一项）；字段名和前端一字不差"""

    flight_no: str = Field(description="航班号，如 CA1501")
    dep_time: str = Field(description="计划起飞时刻 HH:mm")
    arr_time: str = Field(description="计划到达时刻 HH:mm")
    dep_airport: str = Field(description="出发机场三字码或名称，如 PEK")
    arr_airport: str = Field(description="到达机场三字码或名称，如 SHA")
    price: float = Field(default=0, description="票价（元/人）；数据源未返回价格时为 0")
    duration: str = Field(default="", description="历时 HH:mm；无法解析时留空")
    # 标识字段：航班号在同一天可能不唯一（不同航段、不同时刻），所以选中、核对、记录都认
    # option_id（= 航班号-起飞时刻-到达机场），前端也不能拿 flight_no 当标识
    option_id: str = Field(
        default="",
        # 字段说明，文档和模型都看它：「该航班的段内唯一标识：`航班…」
        description="该航班的段内唯一标识：`航班号-起飞时刻-到达机场`（如 CA1501-08:00-SHA）",
    )


class FlightSegment(BaseModel):
    """发给前端的一段行程（segments 里的一项）；from 一样用别名"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    segment_id: str = Field(description="段唯一标识，按 legs 顺序生成：s1 / s2 / s3 …")
    from_: str = Field(alias="from", description="该段出发城市")
    to: str = Field(description="该段到达城市")
    date: str = Field(description="该段乘机日期 YYYY-MM-DD")
    flight_list: list[FlightOption] = Field(
        default_factory=list,
        description="该段候选航班（已按起飞时间升序）；查询失败时为空数组，前端置灰该段",
    )
    # 这一段的参考价：票价接口只给了"这条航线 XX 元起"、对不上具体航班时放在这里。
    #   不能把它挨个填进 flight_list 每一班的 price（同一航线每班价格不一样，填了就是编）。
    #   前端可以在段标题旁边显示"¥XXX 起"；是 0 表示这一段票价不知道
    low_price: float = Field(
        default=0, description="该段航线最低参考票价（元/人）；未取到为 0"
    )


class FlightMultiSegmentPayload(BaseModel):
    """发给前端的完整卡片数据（segments 有几项，前端就显示几步）"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    skill_name: Literal["flight_multi_segment"] = FLIGHT_MULTI_SEGMENT_SKILL
    segments: list[FlightSegment] = Field(
        default_factory=list, description="全部行程段，顺序与入参 legs 完全一致"
    )


class FlightSubmitSelection(BaseModel):
    """前端提交的一段选择（认 option_id；flight_no 只是显示和记日志用）"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    segment_id: str = Field(description="段标识，必须存在于下发 payload 的 segments 中")
    option_id: str = Field(
        default="",
        description="选中航班的段内唯一标识（下发 payload 里该航班的 option_id）",
    )
    # 航班号：默认 空字符串
    flight_no: str = Field(default="", description="航班号（随 option_id 一起回显，仅作展示）")


class FlightSubmitPayload(BaseModel):
    """前端提交的全部选择（每段都选好以后一次提交）"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    skill_name: Literal["flight_multi_segment"] = FLIGHT_MULTI_SEGMENT_SKILL
    segments: list[FlightSubmitSelection] = Field(
        description="全部段的选中结果，顺序不限（后端按 segment_id 归位）"
    )


class FlightSubmitResult(BaseModel):
    """提交的核对结果（只核对内容对不对，不检查时间）"""

    ok: bool = Field(description="全部段校验通过为 True")
    code: str = Field(
        description=(
            "结果码：OK / EMPTY_SELECTION / MISSING_OPTION_ID / SEGMENT_NOT_FOUND / "
            "FLIGHT_NOT_FOUND / INCOMPLETE / NO_PAYLOAD / INVALID_PAYLOAD / STEP_MISMATCH"
        )
    )
    msg: str = Field(description="面向 Agent 的中文说明")
    accepted: list[FlightSubmitSelection] = Field(
        default_factory=list, description="校验通过的选中项（原样回显）"
    )
    # 每段选中的文字（"北京→上海 CA1501 08:00-10:00 PEK→SHA"）：
    # 提交成功后接口用它拼一句"用户消息"，接着跑住宿步，所以要带出去
    texts: list[str] = Field(
        default_factory=list, description="已选定各段的展示文本，按行程段顺序排列"
    )
    already_applied: bool = Field(
        default=False, description="状态机已经过了交通步，这次是重复提交；接口只回执，不再续跑"
    )
