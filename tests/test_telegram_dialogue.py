import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telethon import TelegramClient, events, types
from telethon.sessions import MemorySession
from telethon.errors import FloodWaitError

from test_crm import crm
from recruitflow.config import Settings
from recruitflow.questionnaire import Questionnaire, TelegramDialogue, run_telegram
from userbot.config import Config
from userbot.telegram import TelegramGateway
from zoneinfo import ZoneInfo


def event(text='Привет',mid=1,**changes):
    now=datetime.now(timezone.utc)
    values=dict(out=False,is_private=True,chat_id=42,sender_id=42,id=mid,raw_text=text,
        message=SimpleNamespace(fwd_from=None,action=None,media=None,date=now),
        input_chat=types.InputPeerUser(42,123),input_sender=types.InputPeerUser(42,123),
        sender=types.User(id=42,bot=False), get_input_chat=AsyncMock(return_value=None),
        get_input_sender=AsyncMock(return_value=None))
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.mark.parametrize('changes',[{'out':True},{'is_private':False},{'chat_id':99},{'sender_id':99},
    {'message':SimpleNamespace(fwd_from=True,action=None,media=None,date=datetime.now(timezone.utc))},
    {'message':SimpleNamespace(fwd_from=None,action=object(),media=None,date=datetime.now(timezone.utc))},
    {'message':SimpleNamespace(fwd_from=None,action=None,media=object(),date=datetime.now(timezone.utc))},
    {'message':SimpleNamespace(fwd_from=None,action=None,media=None,date=datetime.now(timezone.utc)-timedelta(days=1))}])
async def test_adapter_filters_disallowed_events(crm,changes):
    gateway=SimpleNamespace(send=AsyncMock())
    q=Questionnaire(crm,{42})
    handler=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),sleep=AsyncMock())
    await handler.handle(event(**changes))
    gateway.send.assert_not_called()
    assert not q.state.records


async def test_real_telethon_event_uses_input_peer_without_dialog_scan(crm):
    client=TelegramClient(MemorySession(),123,'a'*32)
    now=datetime.now(timezone.utc)
    # Telethon constructs private incoming peers from UpdateShortMessage.user_id.
    update=events.NewMessage.build(types.UpdateShortMessage(id=1,user_id=42,message='Привет',pts=1,
        pts_count=1,date=now,out=False),self_id=7)
    update._entities={42:types.User(id=42,access_hash=123,first_name='Synthetic')}
    update._set_client(client)
    async def sending(peer,text,**kwargs):
        if isinstance(peer,int):
            raise ValueError('numeric ID without cached access hash')
        assert isinstance(peer,types.InputPeerUser) and peer.user_id==42
        assert text.startswith(('Здравствуйте','Добрый день')) and 'Userbot' not in text
    client.send_message=AsyncMock(side_effect=sending)
    client.iter_dialogs=Mock(side_effect=AssertionError('must not scan dialogs'))
    handler=TelegramDialogue(Questionnaire(crm,{42}),TelegramGateway(client,prefix=''),now-timedelta(seconds=1),sleep=AsyncMock())
    await handler.handle(update)
    client.send_message.assert_awaited_once()
    client.iter_dialogs.assert_not_called()


@pytest.mark.parametrize('failure',[TimeoutError('synthetic personal text'),FloodWaitError(None,capture=60)])
async def test_delivery_failure_no_replay_or_log_payload(crm,failure,caplog,monkeypatch):
    import logging
    monkeypatch.setattr(logging.getLogger('userbot'),'propagate',True)
    client=SimpleNamespace(send_message=AsyncMock(side_effect=failure))
    q=Questionnaire(crm,{42})
    handler=TelegramDialogue(q,TelegramGateway(client),datetime.now(timezone.utc)-timedelta(seconds=1),sleep=AsyncMock())
    await asyncio.gather(*(handler.handle(event()) for _ in range(5)))
    assert client.send_message.await_count==1
    assert 'synthetic personal text' not in caplog.text
    assert q.drafts[42].step=='ready'
    assert handler.pending==0
    client.send_message.side_effect=None
    # A new user message can request the current question. Clear only fake cooldown.
    handler.gateway.blocked_until=0
    await handler.handle(event('повторите вопрос',2))
    assert client.send_message.await_count==2


async def test_missing_peer_fails_closed_without_numeric_resolution(crm):
    q=Questionnaire(crm,{42})
    gateway=SimpleNamespace(send=AsyncMock())
    handler=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),sleep=AsyncMock())
    await handler.handle(event(input_chat=None,input_sender=None))
    gateway.send.assert_not_called()
    assert not q.state.records


async def test_adapter_serializes_different_messages(crm):
    gateway=SimpleNamespace(send=AsyncMock())
    q=Questionnaire(crm,{42})
    handler=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),sleep=AsyncMock())
    await asyncio.gather(handler.handle(event('Привет',1)),handler.handle(event('да',2)),handler.handle(event('Анна',3)))
    assert q.drafts[42].step=='consent' and gateway.send.await_count==3


async def test_telegram_lifecycle_registration_and_cancellation(crm,tmp_path,monkeypatch):
    import userbot.telegram
    settings=Settings(tmp_path,telegram=True,allowed_chats=(42,))
    config=Config(123,'a'*32,tmp_path,ZoneInfo('UTC'),tmp_path/'logs')
    monkeypatch.setattr(Config,'load',lambda:config)
    connected=asyncio.Event()
    async def waiting():
        connected.set()
        await asyncio.Event().wait()
    client=SimpleNamespace(session=SimpleNamespace(auth_key=object(),save_entities=True),
        connect=AsyncMock(),get_me=AsyncMock(return_value=SimpleNamespace(id=7,bot=False)),
        disconnect=AsyncMock(),add_event_handler=Mock(),run_until_disconnected=waiting)
    monkeypatch.setattr(userbot.telegram,'build_client',lambda config:client)
    task=asyncio.create_task(run_telegram(settings,crm))
    await asyncio.wait_for(connected.wait(),2)
    builder=client.add_event_handler.call_args.args[1]
    assert isinstance(builder,events.NewMessage) and builder.incoming
    assert builder.chats==[42] and client.session.save_entities is False
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    client.disconnect.assert_awaited_once()


async def test_missing_telegram_session_never_connects(crm,tmp_path,monkeypatch):
    import userbot.telegram
    settings=Settings(tmp_path,telegram=True,allowed_chats=(42,))
    monkeypatch.setattr(Config,'load',lambda:Config(123,'a'*32,tmp_path,ZoneInfo('UTC'),tmp_path/'logs'))
    client=SimpleNamespace(session=SimpleNamespace(auth_key=None),connect=AsyncMock(),disconnect=AsyncMock())
    monkeypatch.setattr(userbot.telegram,'build_client',lambda config:client)
    with pytest.raises(RuntimeError,match='missing'):
        await run_telegram(settings,crm)
    client.connect.assert_not_called()
    client.disconnect.assert_awaited_once()
