from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from conftest import event
from userbot.storage.repository import Repository


@pytest.mark.parametrize("command,expected", [(".help", ".delnote"), (".ping", "Pong!"),
    (".id", "ID аккаунта: 42"), (".time", "Asia/Bangkok"), (".notes", "пока нет"),
    (".stats", "пока пуста"), (".help extra", "не принимает"),
    (".delnote 0", "положительное"), (".delnote abc", "положительное"),
    (".delnote 999", "не найдена"), (".save", "Укажите текст"),
    (".save " + "x" * 3001, "3000"), (".notes 2", "страницы нет"),
    (".notes -1", "положительное"), (".stats extra", "без аргументов")])
async def test_command_responses(router, client, command, expected):
    await router.handle(event(command))
    assert expected in client.send_message.call_args.args[1]
    assert client.send_message.call_args.kwargs['parse_mode'] is None


async def test_notes_lifecycle(router, client, db):
    for i in range(6):
        await router.handle(event(f".save заметка {i}\n😀", i + 1))
    await router.handle(event(".notes", 7))
    response = client.send_message.call_args.args[1]
    assert "Страница 1/2" in response and "#6" in response
    assert "#1 ·" not in response
    await router.handle(event(".notes 2", 8))
    assert "#1" in client.send_message.call_args.args[1]
    await router.handle(event(".delnote 1", 9))
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 5
    await router.handle(event(".stats", 10))
    assert ".save: успешно — 6" in client.send_message.call_args.args[1]
    assert ".stats:" not in client.send_message.call_args.args[1]


async def test_save_reply(router, db):
    await router.handle(event(".save", is_reply=True,
        get_reply_message=AsyncMock(return_value=SimpleNamespace(message="ответ 😀"))))
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[1][0]['text'] == "ответ 😀"


async def test_long_emoji_previews_fit_telegram(router, client):
    for i in range(5):
        await router.handle(event(".save " + "😀" * 3000, i + 1))
    await router.handle(event(".notes", 9))
    assert len(client.send_message.call_args.args[1].encode("utf-16-le")) // 2 < 4096
