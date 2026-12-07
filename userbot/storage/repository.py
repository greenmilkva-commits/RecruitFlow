from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Repository:
    """Methods are used inside one Database.transaction context."""

    def __init__(self, connection, owner_id):
        self.db = connection
        self.owner = owner_id

    async def seen(self, chat, message):
        async with self.db.execute(
            "SELECT 1 FROM command_runs WHERE owner_id=? AND chat_id=? AND message_id=?",
            (self.owner, chat, message),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def save(self, text):
        async with self.db.execute("INSERT INTO notes(owner_id,text,created_at) VALUES(?,?,?)",
                                   (self.owner, text, utc_now())) as cursor:
            return cursor.lastrowid

    async def notes(self, page):
        async with self.db.execute("SELECT COUNT(*) FROM notes WHERE owner_id=?", (self.owner,)) as cursor:
            count = (await cursor.fetchone())[0]
        async with self.db.execute(
            "SELECT * FROM notes WHERE owner_id=? ORDER BY id DESC LIMIT 5 OFFSET ?",
            (self.owner, (page - 1) * 5),
        ) as cursor:
            return count, await cursor.fetchall()

    async def delete(self, note_id):
        async with self.db.execute("DELETE FROM notes WHERE owner_id=? AND id=?", (self.owner, note_id)) as cursor:
            return cursor.rowcount > 0

    async def record(self, chat, message, command, status, duration, error=None):
        await self.db.execute(
            "INSERT INTO command_runs(owner_id,chat_id,message_id,command,status,duration_ms,created_at,error_code) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (self.owner, chat, message, command, status, duration, utc_now(), error),
        )

    async def stats(self):
        async with self.db.execute(
            "SELECT command,status,COUNT(*) AS count FROM command_runs WHERE owner_id=? "
            "GROUP BY command,status ORDER BY command,status", (self.owner,),
        ) as cursor:
            return await cursor.fetchall()

    async def delivery(self, chat, message, state):
        await self.db.execute("UPDATE command_runs SET delivery=? WHERE owner_id=? AND chat_id=? AND message_id=?",
                              (state, self.owner, chat, message))
