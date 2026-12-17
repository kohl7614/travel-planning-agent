import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.base import engine, init_db


async def main() -> None:
    await init_db()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
