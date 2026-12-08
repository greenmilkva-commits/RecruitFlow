from userbot.storage.database import Database


class CRMDatabase(Database):
    """Reuse the original connection and cancellation-safe transaction manager."""

    async def open(self):
        await super().open()
        try:
            await self.connection.create_function("casefold",1,lambda value: str(value or "").casefold(),deterministic=True)
            await self.connection.execute("PRAGMA foreign_keys=ON")
            await self.connection.execute("PRAGMA secure_delete=ON")
            await self.connection.executescript("""
            BEGIN;
            CREATE TABLE IF NOT EXISTS crm_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT OR IGNORE INTO crm_meta VALUES ('schema_version', '1');
            CREATE TABLE IF NOT EXISTS vacancies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                department TEXT NOT NULL,
                salary TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed')),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                telegram_id INTEGER UNIQUE,
                vacancy_id INTEGER NOT NULL REFERENCES vacancies(id),
                experience TEXT NOT NULL DEFAULT '',
                salary TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','screening','interview','offer','hired','rejected')),
                source TEXT NOT NULL CHECK(source IN ('manual','telegram','demo')),
                consent_at TEXT NOT NULL,
                consent_version TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS candidates_vacancy ON candidates(vacancy_id,status);
            CREATE TABLE IF NOT EXISTS demo_submissions (
                token TEXT PRIMARY KEY,
                candidate_id INTEGER NOT NULL UNIQUE REFERENCES candidates(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS candidate_answers (
                candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
                location TEXT NOT NULL,
                education TEXT NOT NULL,
                age TEXT NOT NULL DEFAULT '',
                hobby TEXT NOT NULL DEFAULT '',
                desired_rate TEXT NOT NULL,
                minimum_rate TEXT NOT NULL,
                portfolio TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS interviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
                starts_at TEXT NOT NULL,
                duration INTEGER NOT NULL CHECK(duration BETWEEN 15 AND 180),
                location TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','done','cancelled')),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
                old_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            COMMIT;
            """)
            async with self.connection.execute("SELECT value FROM crm_meta WHERE key='schema_version'") as cur:
                if (await cur.fetchone())[0] != "1":
                    raise RuntimeError("Unsupported CRM schema")
        except BaseException:
            await self.close()
            raise
