import asyncio

import pytest

from userbot.storage.database import Database
from userbot.storage.repository import Repository


async def test_persistence_and_owner_isolation(tmp_path):
    path = tmp_path / "кириллица.sqlite3"
    db = Database(path)
    await db.open()
    async with db.transaction() as conn:
        note_id = await Repository(conn, 1).save("Привет 😀 '); DROP TABLE notes; --")
    await db.close()
    await db.open()
    try:
        async with db.transaction() as conn:
            assert (await Repository(conn, 1).notes(1))[0] == 1
            assert (await Repository(conn, 2).notes(1))[0] == 0
            assert not await Repository(conn, 2).delete(note_id)
            assert await Repository(conn, 1).delete(note_id)
    finally:
        await db.close()


async def test_rollback(db):
    with pytest.raises(RuntimeError):
        async with db.transaction() as conn:
            await Repository(conn, 42).save("rollback")
            raise RuntimeError()
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 0


async def test_parallel_transactions(db):
    async def save(index):
        async with db.transaction() as conn:
            await Repository(conn, 42).save(str(index))
    await asyncio.gather(*(save(i) for i in range(20)))
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 20


async def test_cancellation_rolls_back(db):
    with pytest.raises(asyncio.CancelledError):
        async with db.transaction() as conn:
            await Repository(conn, 42).save("cancelled")
            raise asyncio.CancelledError()
    async with db.transaction() as conn:
        assert (await Repository(conn, 42).notes(1))[0] == 0
