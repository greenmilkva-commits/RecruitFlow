from userbot.models import UserError


def positive_integer(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 18 or int(value) < 1:
        raise UserError("Ожидается положительное целое число.")
    return int(value)


async def execute(command, args, repo, reply_text=None):
    if command == "save":
        text = (args or reply_text or "").strip()
        if not text:
            raise UserError("Укажите текст: .save <текст>, либо ответьте на текстовое сообщение.")
        if len(text) > 3000:
            raise UserError("Максимальная длина заметки — 3000 символов.")
        note_id = await repo.save(text)
        return f"Заметка #{note_id} сохранена."
    if command == "delnote":
        note_id = positive_integer(args)
        if not await repo.delete(note_id):
            raise UserError("Заметка не найдена.")
        return f"Заметка #{note_id} удалена."
    page = positive_integer(args) if args else 1
    count, rows = await repo.notes(page)
    if not count and page == 1:
        return "Заметок пока нет. Используйте .save <текст>."
    pages = max(1, (count + 4) // 5)
    if page > pages:
        raise UserError(f"Такой страницы нет. Всего страниц: {pages}.")
    lines = [f"Заметки: {count}. Страница {page}/{pages}."]
    for row in rows:
        preview = row['text'].replace('\n', ' ').replace('\r', ' ')
        preview = preview[:240] + ("…" if len(preview) > 240 else "")
        lines.append(f"#{row['id']} · {row['created_at']}\n{preview}")
    return "\n\n".join(lines)
