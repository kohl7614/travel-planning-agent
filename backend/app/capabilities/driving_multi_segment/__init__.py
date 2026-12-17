"""多段自驾卡片（skill_name = driving_multi_segment）

数据结构在 driving_skill_schema.py，查路线、核对提交在 driving_agent_tool.py，和状态机怎么接在 driving_flow.py
"""
from app.capabilities.driving_multi_segment.driving_agent_tool import (
    build_driving_multi_segment_payload,
    validate_driving_submission,
)
from app.capabilities.driving_multi_segment.driving_skill_schema import (
    DRIVING_MULTI_SEGMENT_SKILL,
    DrivingMultiSegmentPayload,
    DrivingSubmitResult,
)

__all__ = [
    "DRIVING_MULTI_SEGMENT_SKILL",
    "DrivingMultiSegmentPayload",
    "DrivingSubmitResult",
    "build_driving_multi_segment_payload",
    "validate_driving_submission",
]
