from types import SimpleNamespace
import asyncio

import pytest

from conftest import event
from userbot.storage.repository import Repository


@pytest.mark.parametrize("changes", [dict(out=False), dict(is_private=False), dict(chat_id=99),
    dict(sender_id=99), dict(message=SimpleNamespace(fwd_from=True)), dict(raw_text="hello"),
    dict(raw_text=""), dict(raw_text="Userbot\n.save malicious")])
async def test_ignored_events(router, db, client, changes):
    await router.handle(event(".save secret", **changes))
    client.send_message.assert_not_called()
    async with db.transaction() as conn:
        assert not await Repository(conn, 42).stats()
        assert (await Repository(conn, 42).notes(1))[0] == 0


async def test_duplicate_save(router, db, client):
    await router.handle(event(".save Привет 😀"))
    await router.handle(event(".save Привет 😀"))
    assert client.send_message.await_count == 1
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 1
        assert (await Repository(conn, 42).stats())[0]['count'] == 1


async def test_delivery_failure_does_not_repeat_mutation(router, db, client):
    client.send_message.side_effect = TimeoutError("private contents")
    await router.handle(event(".save one"))
    await router.handle(event(".save one"))
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 1
        async with conn.execute("SELECT status,delivery FROM command_runs") as cursor:
            row = await cursor.fetchone()
            assert tuple(row) == ("success", "failed")


async def test_unknown_command_no_argument_leak(router, client, db):
    await router.handle(event(".supersecret othersecret"))
    assert "Неизвестная" in client.send_message.call_args.args[1]
    async with db.transaction() as conn:
        rows = await Repository(conn, 42).stats()
        assert rows[0]['command'] == "unknown"
        assert rows[0]['status'] == "error"


async def test_parallel_commands_are_not_lost(router, db):
    await asyncio.gather(*(router.handle(event(f".save note {i}", i + 1)) for i in range(10)))
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 10
    assert router.pending == 0


async def test_queue_is_bounded(router, client):
    router.pending = 32
    await router.handle(event(".ping"))
    client.get_me.assert_not_called()
    client.send_message.assert_not_called()


async def test_record_failure_rolls_back_note(router, db, client, monkeypatch):
    original_record = Repository.record
    calls = 0
    async def failing_record(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("simulated failure after insert")
        return await original_record(self, *args, **kwargs)
    monkeypatch.setattr(Repository, "record", failing_record)
    await router.handle(event(".save must roll back"))
    async with db.transaction() as conn:
        repo = Repository(conn, 42)
        assert (await repo.notes(1))[0] == 0
        assert (await repo.stats())[0]['status'] == "error"
    assert "технической" in client.send_message.call_args.args[1]
