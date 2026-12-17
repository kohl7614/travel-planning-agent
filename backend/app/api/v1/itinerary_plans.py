"""行程清单接口

- GET /api/v1/itinerary-plans/{plan_id} → data 就是 TravelItinerary 的 JSON

是不是这个用户的，在服务层 get_owned_plan 里连会话表核对，所以路径里不需要会话 id；
返回内容由 wrap_json_middleware 包成 {code,msg,data}
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import get_db
from app.models.user import User
from app.api.dependencies import get_current_user
from app.services.itinerary_plan_service import get_owned_plan

router = APIRouter(prefix="/itinerary-plans", tags=["行程清单"])


@router.get("/{plan_id}")
async def get_itinerary_plan(
        plan_id: str,
        user: User = Depends(get_current_user),  # type: ignore
        db: AsyncSession = Depends(get_db),
):
    """取一份行程清单：data 就是 TravelItinerary 的 JSON（前端按 res.data 显示清单页）"""
    # 是不是这个用户的，在服务层连会话表查（别人猜到 plan_id 也看不了）
    plan = await get_owned_plan(db, plan_id, user.id)
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="行程清单不存在")
    return plan.plan_data
