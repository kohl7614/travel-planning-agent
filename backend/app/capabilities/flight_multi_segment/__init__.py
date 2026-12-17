"""多段航班卡片（skill_name = flight_multi_segment）

数据结构在 flight_skill_schema.py，查航班、核对提交在 flight_agent_tool.py，和状态机怎么接在 flight_flow.py
"""
from app.capabilities.flight_multi_segment.flight_agent_tool import (
    build_flight_multi_segment_payload,
    validate_flight_submission,
)
from app.capabilities.flight_multi_segment.flight_skill_schema import (
    FLIGHT_MULTI_SEGMENT_SKILL,
    FlightMultiSegmentPayload,
    FlightSubmitResult,
)

__all__ = [
    "FLIGHT_MULTI_SEGMENT_SKILL",
    "FlightMultiSegmentPayload",
    "FlightSubmitResult",
    "build_flight_multi_segment_payload",
    "validate_flight_submission",
]
