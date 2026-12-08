import pytest

from test_crm import crm
from test_mia_dialogue import ANSWERS
from recruitflow.config import Settings
from recruitflow.conversation_texts import MESSAGE_1, MESSAGE_2, MESSAGE_3
from recruitflow.demo import FICTIONAL_ANSWERS
from recruitflow.dialog_state import DialogState
from recruitflow.questionnaire import Questionnaire
from recruitflow.service import rows


def public_demo(crm,state=None):
    return Questionnaire(crm,(),chat_mode='public',demo=True,auto_confirm=True,synthetic=True,state=state)


@pytest.mark.parametrize('allowlist',['','42','invalid-old-value'])
def test_public_demo_never_requires_allowlist(monkeypatch,allowlist):
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS',allowlist)
    monkeypatch.setenv('RECRUITFLOW_CHAT_MODE','test')
    settings=Settings.load(telegram_demo=True)
    assert settings.chat_mode=='public' and settings.allowed_chats==()


async def test_answers_and_raw_telegram_id_never_persist(crm,tmp_path,caplog):
    path=tmp_path/'state.json'
    state=DialogState(path,'private-test-key')
    q=public_demo(crm,state)
    cid=987654321321
    private=ANSWERS.replace('Анна Тестовая','Секретная Участница').replace('Бангкок, Таиланд, UTC+7','Частный адрес для проверки')
    assert await q.receive(cid,cid,1,'Привет')==MESSAGE_1
    assert await q.receive(cid,cid,2,'Готов')==MESSAGE_2
    assert await q.receive(cid,cid,3,private)==MESSAGE_3
    candidate=(await crm.candidates())[0]
    assert candidate['name']==FICTIONAL_ANSWERS['name'] and candidate['telegram_id'] is None
    details=await crm.candidate(candidate['id'])
    assert details['answers']['location']==FICTIONAL_ANSWERS['location']
    async with crm.db.transaction() as conn:
        dump='\n'.join([line async for line in conn.iterdump()])
    for sensitive in ('Секретная Участница','Частный адрес для проверки',str(cid),'https://example.test/bot'):
        assert sensitive not in dump and sensitive not in path.read_text() and sensitive not in caplog.text
    assert not q.drafts
    restored=public_demo(crm,DialogState(path,'private-test-key'))
    assert await restored.receive(cid,cid,4,'Привет') is None
    assert 'уже есть' in await restored.receive(cid,cid,5,'/anketa')
    assert len(await crm.candidates())==1


async def test_dedup_recovered_from_crm_and_mapping_cascades(crm):
    q=public_demo(crm)
    for mid,text in enumerate(['Привет','Да',ANSWERS],1):
        await q.receive(42,42,mid,text)
    # Simulate lost terminal state after committed save; HMAC key stays the same.
    rebuilt=public_demo(crm)
    assert 'уже есть' in await rebuilt.receive(42,42,4,'/anketa')
    assert len(await crm.candidates())==1
    cid=(await crm.candidates())[0]['id']
    await crm.delete_candidate(cid)
    async with crm.db.transaction() as conn:
        assert not await rows(conn,'SELECT * FROM demo_submissions')


async def test_public_demo_optout_and_distinct_participants(crm):
    q=public_demo(crm)
    await q.receive(42,42,1,'Привет')
    await q.receive(42,42,2,'/stop')
    assert await q.receive(42,42,3,ANSWERS) is None
    for cid in (99,100):
        for mid,text in enumerate(['Привет','Да',ANSWERS],1):
            await q.receive(cid,cid,mid,text)
    assert len(await crm.candidates())==2
    assert all(c['telegram_id'] is None for c in await crm.candidates())
