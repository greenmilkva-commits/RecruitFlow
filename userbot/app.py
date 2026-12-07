import asyncio
import getpass
import logging
import os
import signal
import threading

from telethon import events

from userbot.config import Config, ConfigError
from userbot.instance_lock import InstanceLock
from userbot.logging_config import setup_logging
from userbot.router import Router
from userbot.storage.database import Database
from userbot.telegram import TelegramGateway, build_client


async def console_input(prompt, secret=False):
    """Daemon reader allows cancellation without waiting for blocked console input."""
    loop = asyncio.get_running_loop()
    result = loop.create_future()
    def deliver(value, error):
        if not result.done():
            result.set_exception(error) if error else result.set_result(value)
    def read():
        value, error = None, None
        try:
            value = getpass.getpass(prompt) if secret else input(prompt)
        except Exception as exc:
            error = exc
        try:
            loop.call_soon_threadsafe(deliver, value, error)
        except RuntimeError:
            pass
    threading.Thread(target=read, daemon=True).start()
    return await result


async def run(login=False):
    config = Config.load()
    if os.name != "nt":
        os.umask(0o077)
    config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    setup_logging(config.log_dir)
    with InstanceLock(config.data_dir / "instance.lock"):
        client = build_client(config)
        database = Database(config.data_dir / "userbot.sqlite3")
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        main_task = asyncio.current_task()
        def stop_now():
            stop.set()
            main_task.cancel()
        registered = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_now)
                registered.append(sig)
            except NotImplementedError:
                pass  # Windows: asyncio.run handles KeyboardInterrupt.
        waiters = []
        try:
            if login:
                await client.start(phone=lambda: console_input("Номер телефона: "),
                                   code_callback=lambda: console_input("Код Telegram: ", True),
                                   password=lambda: console_input("Пароль 2FA: ", True))
                print("Авторизация сохранена. Теперь запустите без --login.")
                return
            # Do not make a network connection when the session is absent.
            if not client.session.auth_key:
                raise ConfigError("Нет сессии. Сначала выполните python -m userbot --login")
            await client.connect()
            if not await client.is_user_authorized():
                raise ConfigError("Сессия недействительна. Повторите запуск с --login")
            me = await client.get_me()
            if me is None:
                raise ConfigError("Не удалось подтвердить аккаунт. Повторите запуск с --login")
            if me.bot:
                raise ConfigError("Требуется пользовательский аккаунт, а не бот")
            await database.open()
            router = Router(database, TelegramGateway(client), me, config.timezone)
            client.add_event_handler(router.handle, events.NewMessage(outgoing=True))
            logging.getLogger("userbot").info("started")
            waiters = [asyncio.create_task(stop.wait()), asyncio.ensure_future(client.disconnected)]
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            for waiter in done:
                waiter.result()
            if not stop.is_set():
                raise RuntimeError("Telegram connection ended")
        finally:
            for waiter in waiters:
                waiter.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)
            try:
                await client.disconnect()
            finally:
                await database.close()
                for sig in registered:
                    loop.remove_signal_handler(sig)
                logging.getLogger("userbot").info("stopped")
