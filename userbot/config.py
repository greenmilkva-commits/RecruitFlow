from dataclasses import dataclass, field
import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv


class ConfigError(Exception):
    """Explicitly safe startup diagnostic."""


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str = field(repr=False)
    data_dir: Path
    timezone: ZoneInfo
    log_dir: Path

    @classmethod
    def load(cls, env_file: str = ".env") -> "Config":
        load_dotenv(env_file, override=False)
        try:
            api_id = int(os.environ.get("TELEGRAM_API_ID", ""))
        except ValueError:
            raise ConfigError("TELEGRAM_API_ID должен быть положительным числом") from None
        api_hash = os.environ.get("TELEGRAM_API_HASH", "").strip()
        if not 0 < api_id <= 2147483647 or len(api_hash) != 32 or any(c not in "0123456789abcdefABCDEF" for c in api_hash):
            raise ConfigError("Проверьте TELEGRAM_API_ID и TELEGRAM_API_HASH в .env")
        try:
            zone = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Bangkok"))
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfigError("Неизвестная TIMEZONE; установите tzdata") from None
        return cls(api_id, api_hash, Path(os.getenv("DATA_DIR", "data")).resolve(),
                   zone, Path(os.getenv("LOG_DIR", "logs")).resolve())
