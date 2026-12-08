from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import re
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    demo: bool = False
    timezone: str = "Asia/Bangkok"
    telegram: bool = False
    allowed_chats: tuple[int, ...] = ()
    chat_mode: str = "test"
    manager_contact: str = "@Dmitry_Nilsen"
    vacancy_id: int | None = None
    referral_confirmed: bool = False
    reply_delay_min: float = 3
    reply_delay_max: float = 8
    telegram_demo: bool = False

    @property
    def session_dir(self):
        return self.data_dir.parent / "recruitflow" if self.telegram_demo else self.data_dir

    def access_password(self):
        if not self.telegram_demo:
            return self.secret("access-password.txt")
        value=(self.session_dir / "access-password.txt").read_text(encoding="utf-8").strip()
        if len(value)<32:
            raise ValueError("Existing CRM password required")
        return value

    @classmethod
    def load(cls, demo=False, telegram=False, telegram_demo=False):
        load_dotenv(override=False)
        zone = os.getenv("TIMEZONE", "Asia/Bangkok")
        ZoneInfo(zone)
        allowed = () if telegram_demo else tuple(int(x.strip()) for x in os.getenv("RECRUITFLOW_TEST_CHATS", "").split(",") if x.strip())
        if any(x <= 0 for x in allowed):
            raise ValueError("Разрешены только положительные ID личных тестовых чатов")
        chat_mode = os.getenv("RECRUITFLOW_CHAT_MODE", "test").strip().lower()
        if chat_mode not in {"test", "public"}:
            raise ValueError("RECRUITFLOW_CHAT_MODE должен быть test или public")
        if telegram_demo:
            if demo or telegram:
                raise ValueError("Telegram demo cannot combine launch modes")
            telegram=True
            chat_mode="public"
        if telegram and (demo or (chat_mode == "test" and not allowed)):
            raise ValueError("Telegram требует рабочий режим и явный список RECRUITFLOW_TEST_CHATS")
        root = Path(os.getenv("RECRUITFLOW_DATA_DIR", "data")).resolve()
        contact=os.getenv("RECRUITFLOW_MANAGER_CONTACT","@Dmitry_Nilsen").strip()
        if not re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{4,31}",contact):
            raise ValueError("Некорректный контакт руководителя")
        vacancy_id=int(os.getenv("RECRUITFLOW_VACANCY_ID","") or 0) or None
        confirmed=os.getenv("RECRUITFLOW_REFERRAL_CONFIRMED","false").lower()
        if confirmed not in {"true","false"} or (vacancy_id is not None and vacancy_id<1):
            raise ValueError("Некорректная настройка направления")
        low=float(os.getenv("RECRUITFLOW_REPLY_DELAY_MIN","3"))
        high=float(os.getenv("RECRUITFLOW_REPLY_DELAY_MAX","8"))
        if not 3<=low<=high<=8:
            raise ValueError("Задержка должна быть от 3 до 8 секунд")
        return cls(root / ("telegram-public-demo" if telegram_demo else "demo" if demo else "recruitflow"),
                   demo, zone, telegram, allowed, chat_mode,
                   contact,vacancy_id,confirmed=="true",low,high,telegram_demo)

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
