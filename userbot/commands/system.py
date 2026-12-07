from datetime import datetime

from userbot.commands.registry import COMMANDS
from userbot.models import UserError


def execute(command, args, me, zone, ping_ms=None):
    if args:
        raise UserError("Эта команда не принимает аргументы. См. .help")
    if command == "help":
        return "\n".join(f"{syntax} — {description}" for syntax, description in COMMANDS.values())
    if command == "ping":
        return f"Pong! Запрос Telegram: {ping_ms:.1f} мс"
    if command == "id":
        name = " ".join(filter(None, [me.first_name, me.last_name]))
        return f"Аккаунт: {name}\nUsername: {('@' + me.username) if me.username else 'нет'}\nID аккаунта: {me.id}\nID чата: {me.id}\nТип: Избранное"
    if command == "time":
        return f"{datetime.now(zone):%Y-%m-%d %H:%M:%S %z}\nЗона: {zone.key}"
    raise ValueError("Unsupported system command")
