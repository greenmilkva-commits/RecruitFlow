import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from conftest import event


async def test_cancel_during_begin_leaves_connection_usable(db):
    blocker = sqlite3.connect(db.path)
    blocker.execute("BEGIN IMMEDIATE")
    async def begin():
        async with db.transaction():
            pass
    task = asyncio.create_task(begin())
    await asyncio.sleep(.05)
    task.cancel()
    blocker.rollback()
    blocker.close()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with db.transaction() as conn:
        await conn.execute("SELECT 1")


async def test_storage_failure_still_replies(db, router, client):
    await db.connection.execute("PRAGMA busy_timeout=1")
    blocker = sqlite3.connect(db.path)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        await router.handle(event(".help"))
        assert "Хранилище" in client.send_message.call_args.args[1]
    finally:
        blocker.close()


async def test_ping_rejects_missing_account(router, client):
    client.get_me.return_value = None
    await router.handle(event(".ping"))
    assert "Авторизация недействительна" in client.send_message.call_args.args[1]


async def test_signal_cancels_login(monkeypatch, tmp_path):
    import signal
    from zoneinfo import ZoneInfo
    from userbot import app
    from userbot.config import Config
    config = Config(123, "a" * 32, tmp_path / "data", ZoneInfo("UTC"), tmp_path / "logs")
    monkeypatch.setattr(app.Config, "load", lambda: config)
    entered = asyncio.Event()
    async def start(**kwargs):
        entered.set()
        await asyncio.Event().wait()
    client = SimpleNamespace(start=start, disconnect=AsyncMock())
    monkeypatch.setattr(app, "build_client", lambda config: client)
    handlers = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "add_signal_handler", lambda sig, cb: handlers.__setitem__(sig, cb))
    monkeypatch.setattr(loop, "remove_signal_handler", lambda sig: True)
    task = asyncio.create_task(app.run(login=True))
    await entered.wait()
    handlers[signal.SIGTERM]()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    client.disconnect.assert_awaited_once()
