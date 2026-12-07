import asyncio
import time

from telethon import TelegramClient, errors


class CooldownError(Exception):
    pass


def message_chunks(text, limit=3800):
    """Telegram limits text in UTF-16 units, not Python Unicode code points."""
    chunk=[]
    size=0
    for character in text:
        units=2 if ord(character)>0xFFFF else 1
        if size+units>limit:
            yield "".join(chunk)
            chunk=[]
            size=0
        chunk.append(character)
        size+=units
    if chunk:
        yield "".join(chunk)


class TelegramGateway:
    def __init__(self, client, *, sleep=asyncio.sleep, clock=time.monotonic, prefix="Userbot\n"):
        self.client = client
        self.sleep = sleep
        self.clock = clock
        self.blocked_until = 0.0
        self.prefix = prefix

    async def call(self, operation):
        if self.clock() < self.blocked_until:
            raise CooldownError()
        for attempt in range(2):
            try:
                async with asyncio.timeout(30):
                    return await operation()
            except errors.FloodWaitError as exc:
                self.blocked_until = self.clock() + max(0, exc.seconds)
                if exc.seconds > 10 or attempt:
                    raise CooldownError() from None
                await self.sleep(exc.seconds)
        raise CooldownError()

    async def send(self, chat, message, text):
        # Prefix prevents output (including user text) from becoming a command.
        for chunk in message_chunks(text):
            await self.call(lambda chunk=chunk: self.client.send_message(
                chat, self.prefix + chunk, reply_to=message, parse_mode=None, link_preview=False))


def build_client(config):
    return TelegramClient(str(config.data_dir / "telegram"), config.api_id, config.api_hash,
                          request_retries=1, connection_retries=3, retry_delay=2,
                          auto_reconnect=True, flood_sleep_threshold=0, catch_up=False)
