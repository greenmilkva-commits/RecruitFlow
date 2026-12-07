import asyncio
import logging
import time

from userbot.commands import notes, stats, system
from userbot.commands.registry import COMMANDS
from userbot.models import UserError
from userbot.storage.repository import Repository

logger = logging.getLogger("userbot")


class Router:
    def __init__(self, database, gateway, me, zone):
        self.database, self.gateway, self.me, self.zone = database, gateway, me, zone
        self.lock = asyncio.Lock()
        self.pending = 0

    def accepts(self, event):
        return (event.out and event.is_private and event.chat_id == self.me.id
                and event.sender_id == self.me.id and not event.message.fwd_from
                and bool(event.raw_text) and event.raw_text.startswith("."))

    async def handle(self, event):
        if not self.accepts(event):
            return
        # Do not accumulate an unbounded backlog while waiting for Telegram.
        if self.pending >= 32:
            logger.warning("command_queue_full ignored")
            return
        self.pending += 1
        try:
            async with self.lock:
                try:
                    await self._execute(event)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Never log exception text, requests, event text or credentials.
                    logger.error("command_failure type=%s", type(exc).__name__)
                    try:
                        await self.gateway.send(event.chat_id, event.id,
                                                "Хранилище временно недоступно. Попробуйте позже.")
                    except Exception as delivery_error:
                        logger.warning("error_delivery_failure type=%s", type(delivery_error).__name__)
        finally:
            self.pending -= 1

    async def _execute(self, event):
        pieces = event.raw_text.split(maxsplit=1)
        command = pieces[0][1:].lower()
        args = pieces[1].strip() if len(pieces) > 1 else ""
        known = command in COMMANDS
        stored_command = command if known else "unknown"
        started = time.perf_counter()
        async with self.database.transaction() as connection:
            if await Repository(connection, self.me.id).seen(event.chat_id, event.id):
                return
        ping_ms, reply_text = None, None
        try:
            # Network operations happen outside SQLite transactions.
            if command == "ping" and not args:
                start_ping = time.perf_counter()
                account = await self.gateway.call(lambda: self.gateway.client.get_me())
                if account is None:
                    raise UserError("Авторизация недействительна. Требуется повторный вход.")
                ping_ms = (time.perf_counter() - start_ping) * 1000
            if command == "save" and not args and event.is_reply:
                reply = await self.gateway.call(event.get_reply_message)
                reply_text = reply.message if reply else None
            async with self.database.transaction() as connection:
                repo = Repository(connection, self.me.id)
                if not known:
                    raise UserError("Неизвестная команда. Список: .help")
                if command in ("save", "notes", "delnote"):
                    text = await notes.execute(command, args, repo, reply_text)
                elif command == "stats":
                    text = await stats.execute(args, repo)
                else:
                    text = system.execute(command, args, self.me, self.zone, ping_ms)
                await repo.record(event.chat_id, event.id, stored_command, "success",
                                  (time.perf_counter() - started) * 1000)
            status = "success"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            status = "error"
            text = str(exc) if isinstance(exc, UserError) else "Команда не выполнена из-за технической ошибки. Попробуйте позже."
            async with self.database.transaction() as connection:
                await Repository(connection, self.me.id).record(
                    event.chat_id, event.id, stored_command, status,
                    (time.perf_counter() - started) * 1000, type(exc).__name__)
        delivery = "sent"
        try:
            await self.gateway.send(event.chat_id, event.id, text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            delivery = "failed"
            logger.warning("delivery_failure type=%s", type(exc).__name__)
        async with self.database.transaction() as connection:
            await Repository(connection, self.me.id).delivery(event.chat_id, event.id, delivery)
        logger.info("command=%s status=%s delivery=%s", stored_command, status, delivery)
