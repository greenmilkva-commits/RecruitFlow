from userbot.models import UserError


async def execute(args, repo):
    if args:
        raise UserError("Используйте .stats без аргументов.")
    rows = await repo.stats()
    if not rows:
        return "Статистика пока пуста. Текущий вызов появится в следующем отчёте."
    labels = {"success": "успешно", "error": "ошибок"}
    return "Завершённые команды (до текущего вызова):\n" + "\n".join(
        f".{row['command']}: {labels[row['status']]} — {row['count']}" for row in rows)
