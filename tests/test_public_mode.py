from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from telethon import types

from test_crm import crm
from test_telegram_dialogue import event
from test_mia_dialogue import to_review, receive
from recruitflow.config import Settings
from recruitflow.dialog_state import DialogState
from recruitflow.questionnaire import Questionnaire, TelegramDialogue, run_telegram, PUBLIC_MAX_DRAFTS
from recruitflow.web import create_app


def handler(crm, clock=lambda: 100):
    q=Questionnaire(crm,(),chat_mode='public')
    gateway=SimpleNamespace(send=AsyncMock())
    return TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),own_id=7,clock=clock,sleep=AsyncMock())


def test_default_mode_and_explicit_public(monkeypatch,tmp_path):
    monkeypatch.setattr('recruitflow.config.load_dotenv',lambda **kwargs:None)
    monkeypatch.delenv('RECRUITFLOW_CHAT_MODE',raising=False)
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS','')
    monkeypatch.setenv('RECRUITFLOW_DATA_DIR',str(tmp_path))
    assert Settings.load().chat_mode=='test'
    with pytest.raises(ValueError):
        Settings.load(telegram=True)
    monkeypatch.setenv('RECRUITFLOW_CHAT_MODE','public')
    assert Settings.load(telegram=True).chat_mode=='public'
    with pytest.raises(ValueError):
        Settings.load(demo=True,telegram=True)
    monkeypatch.setenv('RECRUITFLOW_CHAT_MODE','publik')
    with pytest.raises(ValueError):
        Settings.load()


async def test_public_starts_for_unknown_human_and_requires_consent(crm):
    h=handler(crm)
    await h.handle(event())
    h.gateway.send.assert_awaited_once()
    assert h.questionnaire.drafts[42].step=='ready'
    assert not await crm.candidates()


@pytest.mark.parametrize('changes',[
    {'sender':types.User(id=42,bot=True)},
    {'sender':types.User(id=42,is_self=True)},
    {'sender':types.Channel(id=42,title='Synthetic',photo=types.ChatPhotoEmpty(),date=datetime.now(timezone.utc))},
    {'sender':None,'get_sender':AsyncMock(return_value=None)},
    {'out':True}, {'is_private':False}, {'chat_id':7,'sender_id':7},
    {'chat_id':-42,'sender_id':-42}, {'sender_id':99},
])
async def test_public_rejects_nonhuman_or_nonprivate(crm,changes):
    h=handler(crm)
    await h.handle(event(**changes))
    h.gateway.send.assert_not_called()
    assert not h.questionnaire.state.records


async def test_sender_loaded_when_not_in_event_cache(crm):
    h=handler(crm)
    e=event(sender=None,get_sender=AsyncMock(return_value=types.User(id=42,bot=False)))
    await h.handle(e)
    e.get_sender.assert_awaited_once()
    h.gateway.send.assert_awaited_once()


@pytest.mark.parametrize('chat_result',[None,'value_error','peer'])
async def test_input_peer_async_fallbacks_preserved(crm,chat_result):
    h=handler(crm)
    peer=types.InputPeerUser(42,123)
    first=AsyncMock(return_value=peer if chat_result=='peer' else None)
    if chat_result=='value_error':
        first.side_effect=ValueError('missing cached peer')
    e=event(input_chat=None,input_sender=None,get_input_chat=first,get_input_sender=AsyncMock(return_value=peer))
    await h.handle(e)
    first.assert_awaited_once()
    assert e.get_input_sender.await_count==(0 if chat_result=='peer' else 1)
    assert h.gateway.send.call_args.args[0] is peer


async def test_public_rate_limit_does_not_advance_draft_and_honours_stop(crm):
    now=[100]
    h=handler(crm,lambda:now[0])
    await h.handle(event())
    await h.handle(event('да',2))
    assert h.questionnaire.drafts[42].step=='ready'
    now[0]+=2
    await h.handle(event('да',3))
    assert h.questionnaire.drafts[42].step=='consent'
    await h.handle(event('/stop',4))
    assert 42 not in h.questionnaire.drafts
    assert h.questionnaire.state.get(42)['state']=='stopped'
    assert h.gateway.send.await_count==2
    now[0]+=60
    await h.handle(event('Привет',5))
    assert h.gateway.send.await_count==2


async def test_global_rate_limit_and_window_recovery(crm):
    now=[100]
    h=handler(crm,lambda:now[0])
    # Each opt-out gets one response without consuming an active draft slot.
    for cid in range(100,161):
        await h.handle(event('/stop',chat_id=cid,sender_id=cid,sender=types.User(id=cid),
                             input_chat=types.InputPeerUser(cid,123)))
    assert h.gateway.send.await_count==60
    assert h.questionnaire.state.get(160)['state']=='stopped'
    now[0]+=60
    await h.handle(event())
    assert h.gateway.send.await_count==61
    assert len(h.replies)==1


async def test_active_draft_cap_and_expiry(crm):
    now=[100]
    q=Questionnaire(crm,(),chat_mode='public',clock=lambda:now[0])
    for cid in range(100,100+PUBLIC_MAX_DRAFTS):
        assert await q.receive(cid,cid,1,'Привет')
    assert await q.receive(999,999,1,'Привет') is None
    assert len(q.drafts)==PUBLIC_MAX_DRAFTS
    await q.receive(100,100,2,'нет')
    assert await q.receive(999,999,2,'Привет')
    now[0]+=1801
    assert await q.receive(1000,1000,1,'Привет')
    assert len(q.drafts)==1


async def test_public_confirm_persistence_and_no_duplicates(crm,tmp_path):
    path=tmp_path/'state.json'
    q=Questionnaire(crm,(),chat_mode='public',state=DialogState(path,'test-key'))
    await to_review(q)
    assert not await crm.candidates()
    await receive(q,'всё верно')
    assert len(await crm.candidates())==1
    rebuilt=Questionnaire(crm,(),chat_mode='public',state=DialogState(path,'test-key'))
    assert await receive(rebuilt,'Привет') is None
    await receive(rebuilt,'/anketa')
    assert len(await crm.candidates())==1 and not rebuilt.drafts


async def test_public_refusal_survives_restart(crm,tmp_path):
    path=tmp_path/'state.json'
    q=Questionnaire(crm,(),chat_mode='public',state=DialogState(path,'test-key'))
    await receive(q,'Привет')
    await receive(q,'не хочу')
    rebuilt=Questionnaire(crm,(),chat_mode='public',state=DialogState(path,'test-key'))
    assert await receive(rebuilt,'Привет') is None
    assert not rebuilt.drafts and not await crm.candidates()
    assert 'Готовы?' in await receive(rebuilt,'/anketa')


async def test_public_concurrent_and_replayed_events_reply_once(crm):
    import asyncio
    now=[100]
    h=handler(crm,lambda:now[0])
    await asyncio.gather(*(h.handle(event()) for _ in range(10)))
    now[0]+=3
    await h.handle(event())
    h.gateway.send.assert_awaited_once()
    assert h.questionnaire.drafts[42].step=='ready'


async def test_failed_delivery_still_consumes_public_rate_budget(crm):
    h=handler(crm)
    h.gateway.send.side_effect=TimeoutError()
    await h.handle(event())
    await h.handle(event('повторите вопрос',2))
    h.gateway.send.assert_awaited_once()
    assert len(h.replies)==1


@pytest.mark.parametrize('mode,expected',[('test',[42]),('public',None)])
async def test_telethon_registration_mode(crm,tmp_path,monkeypatch,mode,expected):
    from userbot.config import Config
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(Config,'load',lambda:Config(123,'a'*32,tmp_path,ZoneInfo('UTC'),tmp_path/'logs'))
    client=SimpleNamespace(session=SimpleNamespace(auth_key=object()),connect=AsyncMock(),
        get_me=AsyncMock(return_value=SimpleNamespace(id=7,bot=False)),disconnect=AsyncMock(),
        add_event_handler=Mock(),run_until_disconnected=AsyncMock())
    monkeypatch.setattr('userbot.telegram.build_client',lambda config:client)
    await run_telegram(Settings(tmp_path,telegram=True,allowed_chats=(42,),chat_mode=mode),crm)
    callback,builder=client.add_event_handler.call_args.args
    assert builder.incoming and builder.chats==expected
    assert callback.__self__.questionnaire.chat_mode==mode
    assert callback.__self__.own_id==7
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize('mode,label',[('test','Тестовый · список разрешённых ID'),('public','Публичный · входящие личные обращения')])
def test_settings_shows_chat_mode_without_connecting(tmp_path,mode,label):
    with TestClient(create_app(Settings(tmp_path,demo=True,chat_mode=mode))) as client:
        response=client.get('/settings')
        assert response.status_code==200 and label in response.text
        assert 'Отключён' in response.text
