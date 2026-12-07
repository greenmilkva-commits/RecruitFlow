from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from userbot.router import Router
from userbot.storage.database import Database
from userbot.telegram import TelegramGateway


@pytest_asyncio.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    await database.open()
    yield database
    await database.close()


@pytest.fixture
def me():
    return SimpleNamespace(id=42, first_name="Тест", last_name=None, username=None)


@pytest.fixture
def client(me):
    return SimpleNamespace(get_me=AsyncMock(return_value=me), send_message=AsyncMock())


@pytest.fixture
def router(db, client, me):
    return Router(db, TelegramGateway(client), me, ZoneInfo("Asia/Bangkok"))


def event(text, message_id=1, **changes):
    values = dict(out=True, is_private=True, chat_id=42, sender_id=42,
                  message=SimpleNamespace(fwd_from=None), raw_text=text,
                  id=message_id, is_reply=False, get_reply_message=AsyncMock(return_value=None))
    values.update(changes)
    return SimpleNamespace(**values)
