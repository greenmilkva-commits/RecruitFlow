from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from test_crm import crm
from test_mia_dialogue import ANSWERS, receive
from test_telegram_dialogue import event
from test_web import token
from recruitflow.config import Settings
from recruitflow.conversation_texts import MESSAGE_1, MESSAGE_2, MESSAGE_3
from recruitflow.questionnaire import Questionnaire, run_telegram
from recruitflow.web import create_app
from userbot.config import Config


def test_config_demo_overrides_public_and_isolates_data(monkeypatch,tmp_path):
    monkeypatch.setenv('RECRUITFLOW_DATA_DIR',str(tmp_path))
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS','')
    monkeypatch.setenv('RECRUITFLOW_CHAT_MODE','public')
    settings=Settings.load(telegram_demo=True)
    assert settings.telegram and settings.telegram_demo and settings.chat_mode=='public'
    assert settings.data_dir==tmp_path/'telegram-public-demo'
    assert settings.session_dir==tmp_path/'recruitflow'
    assert settings.data_dir!=Settings.load().data_dir


@pytest.mark.parametrize('extra',[{'demo':True},{'telegram':True}])
def test_demo_rejects_unsafe_launch(monkeypatch,extra):
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS','' if not extra else '42')
    with pytest.raises(ValueError):
        Settings.load(telegram_demo=True,**extra)


@pytest.mark.parametrize('ready',['Да','Готов'])
async def test_three_messages_auto_save_fictional_only(crm,ready):
    q=Questionnaire(crm,{42},demo=True,auto_confirm=True)
    assert await receive(q,'Здравствуйте')==MESSAGE_1
    assert await receive(q,ready)==MESSAGE_2
    assert not await crm.candidates()
    assert await receive(q,ANSWERS)==MESSAGE_3
    candidate=(await crm.candidates())[0]
    assert candidate['source']=='demo' and candidate['status']=='new'
    assert candidate['consent_version']=='demo-fictional-no-personal-consent'
    assert await receive(q,'Привет') is None
    assert await q.receive(99,99,1,'Привет') is None
    assert len(await crm.candidates())==1


async def test_refusal_and_bad_answers_do_not_save(crm):
    q=Questionnaire(crm,{42},demo=True,auto_confirm=True)
    await receive(q,'Привет')
    await receive(q,'Готов')
    assert 'пункт 2' in await receive(q,'Неполные ответы')
    assert not await crm.candidates()
    await receive(q,'/stop')
    assert await receive(q,ANSWERS) is None
    assert not q.drafts and not await crm.candidates()


def test_real_mode_cannot_enable_auto_confirmation(crm):
    with pytest.raises(ValueError):
        Questionnaire(crm,{42},auto_confirm=True)


async def test_telegram_demo_adapter_exact_delivery_and_existing_session(crm,tmp_path,monkeypatch):
    settings=Settings(tmp_path/'telegram-public-demo',telegram=True,chat_mode='public',telegram_demo=True)
    settings.prepare()
    settings.session_dir.mkdir()
    config=Config(123,'a'*32,tmp_path,ZoneInfo('UTC'),tmp_path/'logs')
    monkeypatch.setattr(Config,'load',lambda:config)
    client=SimpleNamespace(session=SimpleNamespace(auth_key=object()),connect=AsyncMock(),
        get_me=AsyncMock(return_value=SimpleNamespace(id=7,bot=False)),disconnect=AsyncMock(),
        add_event_handler=Mock(),send_message=AsyncMock())
    def build(config):
        assert config.data_dir==settings.session_dir
        return client
    monkeypatch.setattr('userbot.telegram.build_client',build)
    async def run():
        callback,builder=client.add_event_handler.call_args.args
        assert builder.chats is None and builder.incoming
        h=callback.__self__
        assert h.questionnaire.demo and h.questionnaire.auto_confirm and h.questionnaire.synthetic
        h.sleep=AsyncMock()
        for mid,text in enumerate(['Привет','Готов',ANSWERS],1):
            h.clock=lambda mid=mid:mid*10
            await callback(event(text,mid))
        assert [call.args[1] for call in client.send_message.call_args_list]==[MESSAGE_1,MESSAGE_2,MESSAGE_3]
    client.run_until_disconnected=run
    await run_telegram(settings,crm)
    client.disconnect.assert_awaited_once()


def test_web_demo_requires_existing_password_and_uses_separate_db(tmp_path,monkeypatch):
    work=tmp_path/'recruitflow'
    work.mkdir()
    password='synthetic-existing-password-'+'x'*32
    path=work/'access-password.txt'
    path.write_text(password,encoding='utf-8')
    original=path.read_bytes()
    worker=AsyncMock()
    monkeypatch.setattr('recruitflow.web.run_telegram',worker)
    settings=Settings(tmp_path/'telegram-public-demo',telegram=True,chat_mode='public',telegram_demo=True)
    with TestClient(create_app(settings)) as client:
        assert client.get('/',follow_redirects=False).status_code==303
        csrf=token(client,'/login')
        assert client.post('/login',data={'csrf':csrf,'password':password}).status_code==200
        assert client.get('/api/stats').json()['total']==8
        assert 'Telegram-демо' in client.get('/settings').text
        assert client.get('/simulator').status_code==400
    assert path.read_bytes()==original
    assert not (work/'recruitflow.sqlite3').exists()
    assert not (settings.data_dir/'access-password.txt').exists()
    worker.assert_awaited_once()
