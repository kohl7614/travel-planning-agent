"""多段住宿卡片（skill_name = hotel_multi_segment）

数据结构在 hotel_skill_schema.py，查酒店、核对提交在 hotel_agent_tool.py，
解析酒店原文在 hotel_parser.py，和状态机怎么接在 hotel_flow.py
"""
from app.capabilities.hotel_multi_segment.hotel_agent_tool import (
    build_hotel_multi_segment_payload,
    hotel_rank,
    pick_best_hotel,
    validate_hotel_multi_submission,
)
from app.capabilities.hotel_multi_segment.hotel_skill_schema import (
    HOTEL_MULTI_SEGMENT_SKILL,
    HotelMultiSegmentItem,
    HotelMultiSegmentPayload,
    HotelMultiSegmentSubmitPayload,
    HotelMultiSegmentSubmitResult,
)

__all__ = [
    "HOTEL_MULTI_SEGMENT_SKILL",
    "HotelMultiSegmentItem",
    "HotelMultiSegmentPayload",
    "HotelMultiSegmentSubmitPayload",
    "HotelMultiSegmentSubmitResult",
    "build_hotel_multi_segment_payload",
    "hotel_rank",
    "pick_best_hotel",
    "validate_hotel_multi_submission",
]
