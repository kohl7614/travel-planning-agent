"""多段高铁卡片（skill_name = train_multi_segment）

数据结构在 train_skill_schema.py，查车次、核对提交在 train_agent_tool.py，和状态机怎么接在 train_flow.py
"""
from app.capabilities.train_multi_segment.train_agent_tool import (
    build_train_multi_segment_payload,
    train_score,
    validate_train_submission,
)
from app.capabilities.train_multi_segment.train_skill_schema import (
    TRAIN_MULTI_SEGMENT_SKILL,
    TrainMultiSegmentPayload,
    TrainSubmitResult,
)

__all__ = [
    "TRAIN_MULTI_SEGMENT_SKILL",
    "TrainMultiSegmentPayload",
    "TrainSubmitResult",
    "build_train_multi_segment_payload",
    "train_score",
    "validate_train_submission",
]
