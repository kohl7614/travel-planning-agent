"""把已存的行程清单里带 key 的高德静态图地址换成后端代理地址

为什么要跑：以前清单里的地图封面图地址带着高德 key。key 轮换以后，这些旧地址会全部失效（图片裂掉），
而且旧 key 也一直暴露在数据库和浏览器里。

用法（项目根目录）：
    python -m app.scripts.migrate_static_map_urls            # 只统计，不改（默认）
    python -m app.scripts.migrate_static_map_urls --apply    # 真的改
先不带 --apply 跑一遍看要改多少处；改之前建议先备份 itinerary_plans 表。重复执行是安全的（换过的不会再换）
"""
import asyncio
import copy
import sys

from sqlalchemy import select

from app.models.base import async_session_maker
from app.models.itinerary_plan import ItineraryPlan
from app.services.static_map import rewrite_plan_images


async def main(apply: bool) -> None:
    """逐份清单检查；apply 为 False 只统计，为 True 才写回数据库"""
    rows_changed = urls_changed = 0
    async with async_session_maker() as db:
        for row in (await db.execute(select(ItineraryPlan))).scalars():
            new_data, n = rewrite_plan_images(copy.deepcopy(row.plan_data or {}))
            if not n:
                continue
            rows_changed += 1
            urls_changed += n
            if apply:
                row.plan_data = new_data
        if apply:
            await db.commit()
    mode = "已修改" if apply else "需要修改（未改，加 --apply 执行）"
    print(f"{mode}：{rows_changed} 份清单，{urls_changed} 个图片地址")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv[1:]))
