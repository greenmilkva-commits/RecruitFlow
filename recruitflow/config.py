from dataclasses import dataclass
import os
from pathlib import Path
import secrets
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    demo: bool = False
    timezone: str = "Asia/Bangkok"
    telegram: bool = False
    allowed_chats: tuple[int, ...] = ()

    @classmethod
    def load(cls, demo=False, telegram=False):
        load_dotenv(override=False)
        zone = os.getenv("TIMEZONE", "Asia/Bangkok")
        ZoneInfo(zone)
        allowed = tuple(int(x.strip()) for x in os.getenv("RECRUITFLOW_TEST_CHATS", "").split(",") if x.strip())
        if any(x <= 0 for x in allowed):
            raise ValueError("Разрешены только положительные ID личных тестовых чатов")
        if telegram and (demo or not allowed):
            raise ValueError("Telegram требует рабочий режим и явный список RECRUITFLOW_TEST_CHATS")
        root = Path(os.getenv("RECRUITFLOW_DATA_DIR", "data")).resolve()
        return cls(root / ("demo" if demo else "recruitflow"), demo, zone, telegram, allowed)

    def prepare(self):
        if os.name != "nt":
            os.umask(0o077)
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def secret(self, filename):
        path = self.data_dir / filename
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
        value=path.read_text(encoding="utf-8").strip()
        if len(value)<32:
            raise ValueError("Local secret is empty or too short; restore it before starting")
        return value
