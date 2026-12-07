import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from userbot import app
from userbot.config import Config, ConfigError
from userbot.storage.database import Database


@pytest.fixture
def configured_app(monkeypatch, tmp_path, me):
    config = Config(123, "a" * 32, tmp_path / "data", ZoneInfo("UTC"), tmp_path / "logs")
    monkeypatch.setattr(app.Config, "load", lambda: config)
    client = SimpleNamespace(session=SimpleNamespace(auth_key=None), start=AsyncMock(),
        connect=AsyncMock(), disconnect=AsyncMock(), is_user_authorized=AsyncMock(return_value=True),
        get_me=AsyncMock(return_value=SimpleNamespace(**vars(me), bot=False)), add_event_handler=Mock())
    monkeypatch.setattr(app, "build_client", lambda config: client)
    return config, client


async def test_missing_session_never_connects(configured_app):
    _, client = configured_app
    with pytest.raises(ConfigError, match="Нет сессии"):
        await app.run()
    client.connect.assert_not_called()
    client.start.assert_not_called()
    client.disconnect.assert_awaited_once()


async def test_login_is_explicit(configured_app):
    _, client = configured_app
    await app.run(login=True)
    client.start.assert_awaited_once()
    client.disconnect.assert_awaited_once()
    client.add_event_handler.assert_not_called()


async def test_revoked_session(configured_app):
    _, client = configured_app
    client.session.auth_key = object()
    client.is_user_authorized.return_value = False
    with pytest.raises(ConfigError, match="недействительна"):
        await app.run()
    client.start.assert_not_called()
    client.disconnect.assert_awaited_once()


async def test_shutdown_closes_database_and_client(configured_app, monkeypatch):
    config, client = configured_app
    client.session.auth_key = object()
    client.disconnected = asyncio.get_running_loop().create_future()
    ready = asyncio.Event()
    client.add_event_handler.side_effect = lambda *args: ready.set()
    database = Database(config.data_dir / "test.sqlite3")
    monkeypatch.setattr(app, "Database", lambda path: database)
    task = asyncio.create_task(app.run())
    await asyncio.wait_for(ready.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    client.disconnect.assert_awaited_once()
    assert database.connection is None
    builder = client.add_event_handler.call_args.args[1]
    from telethon import events
    assert isinstance(builder, events.NewMessage)
    assert not isinstance(builder, events.MessageEdited)


async def test_failed_connect_disconnects(configured_app):
    _, client = configured_app
    client.session.auth_key = object()
    client.connect.side_effect = OSError("sensitive request")
    with pytest.raises(OSError):
        await app.run()
    client.disconnect.assert_awaited_once()


async def test_account_disappears_during_startup(configured_app):
    _, client = configured_app
    client.session.auth_key = object()
    client.get_me.return_value = None
    with pytest.raises(ConfigError, match="подтвердить"):
        await app.run()
    client.disconnect.assert_awaited_once()
