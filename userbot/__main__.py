import argparse
import asyncio
import sys

from userbot.app import run
from userbot.config import ConfigError


def main():
    parser = argparse.ArgumentParser(description="Личный помощник в Telegram Избранном")
    parser.add_argument("--login", action="store_true", help="Интерактивная авторизация Telegram")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.login))
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Запуск завершён с ошибкой ({type(exc).__name__}). Проверьте настройки, сеть и доступ к DATA_DIR.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
