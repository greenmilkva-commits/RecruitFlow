from types import SimpleNamespace
from unittest.mock import AsyncMock

from userbot.telegram import TelegramGateway, message_chunks


async def test_long_questionnaire_summary_uses_safe_chunks():
    text='Имя: '+'😀'*120+'\nОпыт: '+'😀'*2000
    client=SimpleNamespace(send_message=AsyncMock())
    await TelegramGateway(client).send(42,1,text)
    assert client.send_message.await_count==2
    payloads=[call.args[1] for call in client.send_message.call_args_list]
    assert all(len(p.encode('utf-16-le'))//2<=4096 for p in payloads)
    assert ''.join(p.removeprefix('Userbot\n') for p in payloads)==text
