import asyncio
from unittest.mock import AsyncMock

import pytest
from telethon.errors import FloodWaitError

from conftest import event
from userbot.instance_lock import InstanceLock
from userbot.config import ConfigError
from userbot.logging_config import setup_logging
from userbot.telegram import CooldownError, TelegramGateway


async def test_short_flood_wait(client):
    clock = [0]
    async def sleep(seconds):
        clock[0] += seconds
    gateway = TelegramGateway(client, sleep=sleep, clock=lambda: clock[0])
    operation = AsyncMock(side_effect=[FloodWaitError(None, capture=3), "ok"])
    assert await gateway.call(operation) == "ok"
    assert clock[0] == 3 and operation.await_count == 2


async def test_long_flood_wait_blocks_requests(client):
    sleep = AsyncMock()
    gateway = TelegramGateway(client, sleep=sleep, clock=lambda: 0)
    operation = AsyncMock(side_effect=FloodWaitError(None, capture=60))
    for _ in range(2):
        with pytest.raises(CooldownError):
            await gateway.call(operation)
    assert operation.await_count == 1
    sleep.assert_not_called()


async def test_repeated_flood_wait_is_bounded(client):
    gateway = TelegramGateway(client, sleep=AsyncMock(), clock=lambda: 0)
    operation = AsyncMock(side_effect=FloodWaitError(None, capture=3))
    with pytest.raises(CooldownError):
        await gateway.call(operation)
    assert operation.await_count == 2


async def test_network_failure_then_recovery(router, client):
    client.get_me.side_effect = [TimeoutError(), object()]
    await router.handle(event(".ping", 1))
    assert "технической" in client.send_message.call_args.args[1]
    await router.handle(event(".ping", 2))
    assert "Pong!" in client.send_message.call_args.args[1]


async def test_cancellation_propagates(router, client):
    client.get_me.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await router.handle(event(".ping"))
    assert not router.lock.locked()


def test_instance_lock_released(tmp_path):
    path = tmp_path / "instance.lock"
    with InstanceLock(path):
        with pytest.raises(ConfigError):
            with InstanceLock(path):
                pass
    with InstanceLock(path):
        pass


async def test_logs_do_not_contain_payloads(tmp_path, router, client):
    setup_logging(tmp_path)
    client.send_message.side_effect = RuntimeError("secret_hash_123")
    await router.handle(event(".save private_note_456"))
    text = (tmp_path / "userbot.log").read_text(encoding="utf-8")
    assert "secret_hash_123" not in text and "private_note_456" not in text
    assert "delivery_failure" in text
