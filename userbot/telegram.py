import asyncio
import time

from telethon import TelegramClient, errors


class CooldownError(Exception):
    pass


class TelegramGateway:
    def __init__(self, client, *, sleep=asyncio.sleep, clock=time.monotonic):
        self.client = client
        self.sleep = sleep
        self.clock = clock
        self.blocked_until = 0.0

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
        await self.call(lambda: self.client.send_message(
            chat, "Userbot\n" + text, reply_to=message, parse_mode=None, link_preview=False))


def build_client(config):
    return TelegramClient(str(config.data_dir / "telegram"), config.api_id, config.api_hash,
                          request_retries=1, connection_retries=3, retry_delay=2,
                          auto_reconnect=True, flood_sleep_threshold=0, catch_up=False)
