import asyncio
from contextlib import asynccontextmanager

import pytest

from app.core.event_stream import EventStream
from app.core.session_lock import ConversationLockTimeout, conversation_lock
from app.services import chat_contract_service


def test_lock_wait_times_out_when_same_conversation_is_busy(monkeypatch):
    monkeypatch.setattr("app.core.session_lock.get_async_redis", lambda: None)

    async def scenario():
        async with conversation_lock("busy", wait_seconds=0.05):
            try:
                async with conversation_lock("busy", wait_seconds=0.05):
                    return False
            except ConversationLockTimeout:
                return True

    assert asyncio.run(scenario()) is True


def test_turn_startup_error_does_not_expose_internal_exception(monkeypatch):
    @asynccontextmanager
    async def no_lock(_conversation_id):
        yield

    monkeypatch.setattr(chat_contract_service, "conversation_lock", no_lock)

    async def fail():
        raise RuntimeError("database password leaked")

    events = []

    async def scenario():
        stream = EventStream()
        await chat_contract_service._run_in_order("c1", fail, stream)
        async for event in stream:
            events.append(event)

    asyncio.run(scenario())

    assert events
    assert all("database password leaked" not in str(event) for event in events)


def test_produce_opens_its_own_session(monkeypatch):
    seen = {}

    @asynccontextmanager
    async def fake_session():
        yield "fresh-session"

    async def fake_turn(db, *args, **kwargs):
        seen["db"] = db

    monkeypatch.setattr(chat_contract_service, "async_session_maker", fake_session)
    monkeypatch.setattr(chat_contract_service, "_produce_turn", fake_turn)

    async def scenario():
        await chat_contract_service._produce("u1", "c1", "hello", EventStream())

    asyncio.run(scenario())
    assert seen["db"] == "fresh-session"


def test_event_stream_cancel_cancels_attached_task():
    async def scenario():
        async def sleeper():
            await asyncio.sleep(10)

        stream = EventStream()
        task = asyncio.create_task(sleeper())
        stream.attach_task(task)
        stream.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
