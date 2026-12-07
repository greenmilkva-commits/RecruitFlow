import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()
        self.connection = None

    async def open(self):
        self.connection = await aiosqlite.connect(self.path, isolation_level=None)
        self.connection.row_factory = aiosqlite.Row
        try:
            await self.connection.execute("PRAGMA busy_timeout=5000")
            async with self.connection.execute("PRAGMA user_version") as cursor:
                version = (await cursor.fetchone())[0]
            if version not in (0, 1):
                raise RuntimeError("Unsupported database schema")
            await self.connection.executescript("""
                BEGIN;
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS command_runs (
                    owner_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    command TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    error_code TEXT,
                    delivery TEXT NOT NULL DEFAULT 'pending',
                    PRIMARY KEY(owner_id, chat_id, message_id)
                );
                PRAGMA user_version=1;
                COMMIT;
            """)
        except BaseException:
            await self.close()
            raise

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            try:
                await self.connection.execute("BEGIN IMMEDIATE")
                yield self.connection
                await self.connection.commit()
            except BaseException:
                # SQLite worker jobs continue after their awaiting task is cancelled.
                # Queue rollback behind BEGIN/COMMIT and wait before releasing the lock.
                cleanup = asyncio.create_task(self.connection.rollback())
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        continue
                cleanup.result()
                raise

    async def close(self):
        if self.connection:
            await self.connection.close()
            self.connection = None
