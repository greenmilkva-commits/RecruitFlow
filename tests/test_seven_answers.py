import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon import types

from test_crm import crm
from test_mia_dialogue import ANSWERS, receive, to_review
from test_telegram_dialogue import event
from recruitflow.config import Settings
from recruitflow.conversation_texts import MESSAGE_1, MESSAGE_2, MESSAGE_3
from recruitflow.database import CRMDatabase
from recruitflow.numbered_answers import parse_answers
from recruitflow.questionnaire import Questionnaire, TelegramDialogue
from recruitflow.service import CRM, ValidationError, rows


@pytest.mark.parametrize('marker',['.',')',':','️⃣',' '])
def test_numbering_and_multiline_answers(marker):
    text=ANSWERS
    for number in range(1,8):
        text=text.replace(f'{number}. ',f'{number}{marker} ')
    parsed=parse_answers(text.replace('три года','три года\nРаботала с API'))
    assert parsed['name']=='Анна Тестовая'
    assert 'Работала с API' in parsed['experience']
    assert parsed['desired_rate']=='1000' and parsed['minimum_rate']=='700'


@pytest.mark.parametrize('text',[
    ANSWERS+'\n1. Дубликат', ANSWERS+'\n8. Лишнее', ANSWERS.replace('2. Бангкок, Таиланд, UTC+7\n',''),
    ANSWERS.replace('Высшее, информатика','30 лет'), ANSWERS.replace('1000 / 700 рублей','-1000 / 700'),
    ANSWERS.replace('https://example.test/bot',''), 'x'*6001,
])
def test_bad_answers_rejected(text):
    with pytest.raises(ValidationError):
        parse_answers(text)


@pytest.mark.parametrize('education,age',[('Высшее, информатика',''),('30 лет, высшее','30'),('30, высшее','30')])
def test_age_and_hobby_optional(education,age):
    parsed=parse_answers(ANSWERS.replace('Высшее, информатика',education).replace('4. Чтение\n',''))
    assert parsed['age']==age and parsed['hobby']=='' and parsed['education']


async def test_exact_messages_and_separate_consent(crm):
    q=Questionnaire(crm,{42},referral_confirmed=True)
    assert await receive(q,'Привет')==MESSAGE_1
    notice=await receive(q,'да')
    assert 'автоматизированный' in notice and 'хранение' in notice
    assert 'consent_at' not in q.drafts[42].values
    await receive(q,ANSWERS)
    assert q.drafts[42].step=='consent' and not await crm.candidates()
    assert await receive(q,'да')==MESSAGE_2
    await receive(q,ANSWERS)
    assert not await crm.candidates()
    assert await receive(q,'подтверждаю')==MESSAGE_3
    candidate=await crm.candidate((await crm.candidates())[0]['id'])
    assert candidate['status']=='new'  # no automatic hiring or interview decision
    assert candidate['answers']['location']=='Бангкок, Таиланд, UTC+7'


async def test_custom_contact_and_unconfirmed_referral(crm):
    q=Questionnaire(crm,{42},manager_contact='@Other_Manager')
    await to_review(q)
    response=await receive(q,'подтверждаю')
    assert 'пока не подтверждено' in response and '@Other_Manager' not in response
    await crm.delete_candidate((await crm.candidates())[0]['id'])
    q=Questionnaire(crm,{42},manager_contact='@Other_Manager',referral_confirmed=True)
    await to_review(q)
    assert await receive(q,'подтверждаю')==MESSAGE_3.replace('@Dmitry_Nilsen','@Other_Manager')


async def test_closed_vacancy_never_claims_open(crm):
    await crm.vacancy_status(1,'closed')
    q=Questionnaire(crm,{42},referral_confirmed=True)
    assert await receive(q,'Привет')!=MESSAGE_1
    assert not q.drafts and not await crm.candidates()


async def test_additive_schema_keeps_legacy_data_and_cascades(crm):
    cid=await crm.add_candidate(name='Старая анкета',vacancy_id=1,consent=True)
    async with crm.db.transaction() as conn:
        await conn.execute('DROP TABLE candidate_answers')
    await crm.db.close()
    await crm.db.open()
    assert (await crm.candidate(cid))['name']=='Старая анкета'
    assert (await crm.candidate(cid))['answers'] is None
    q=Questionnaire(crm,{42})
    await to_review(q)
    await receive(q,'подтверждаю')
    new_id=await crm.telegram_candidate_id(42)
    await crm.db.close()
    await crm.db.open()
    assert (await crm.candidate(new_id))['answers']['minimum_rate']=='700'
    await crm.delete_candidate(new_id)
    async with crm.db.transaction() as conn:
        assert not await rows(conn,'SELECT * FROM candidate_answers')


async def test_extra_fields_failure_rolls_back_entire_candidate(crm):
    async with crm.db.transaction() as conn:
        await conn.execute("CREATE TRIGGER fail_answers BEFORE INSERT ON candidate_answers BEGIN SELECT RAISE(ABORT,'synthetic'); END")
    q=Questionnaire(crm,{42})
    await to_review(q)
    await receive(q,'подтверждаю')
    assert not await crm.candidates()


async def test_delay_does_not_block_other_candidates(crm):
    q=Questionnaire(crm,(),chat_mode='public')
    started=[asyncio.Event(),asyncio.Event()]
    release=asyncio.Event()
    delays=[]
    async def sleep(seconds):
        delays.append(seconds)
        started[len(delays)-1].set()
        await release.wait()
    gateway=SimpleNamespace(send=AsyncMock())
    h=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),sleep=sleep)
    first=asyncio.create_task(h.handle(event()))
    second=None
    try:
        await asyncio.wait_for(started[0].wait(),2)
        second=asyncio.create_task(h.handle(event(chat_id=43,sender_id=43,sender=types.User(id=43),input_chat=types.InputPeerUser(43,1))))
        await asyncio.wait_for(started[1].wait(),2)
        assert set(q.drafts)=={42,43} and all(3<=delay<=8 for delay in delays)
        gateway.send.assert_not_called()
    finally:
        release.set()
        await asyncio.gather(*[task for task in (first,second) if task])
    assert gateway.send.await_count==2 and not h.chat_locks and h.pending==0


async def test_vacancy_closes_during_delay(crm):
    q=Questionnaire(crm,{42},referral_confirmed=True)
    await to_review(q)
    async def sleep(seconds):
        await crm.vacancy_status(1,'closed')
    gateway=SimpleNamespace(send=AsyncMock())
    h=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),sleep=sleep)
    await h.handle(event('подтверждаю',mid=10))
    assert 'пока не подтверждено' in gateway.send.call_args.args[2]
    assert len(await crm.candidates())==1


@pytest.mark.parametrize('low,high',[('2','8'),('3','9'),('8','3'),('nan','8')])
def test_delay_config_validation(monkeypatch,low,high):
    monkeypatch.setenv('RECRUITFLOW_REPLY_DELAY_MIN',low)
    monkeypatch.setenv('RECRUITFLOW_REPLY_DELAY_MAX',high)
    with pytest.raises(ValueError):
        Settings.load()


def test_config_contact_and_delay(monkeypatch):
    monkeypatch.setenv('RECRUITFLOW_MANAGER_CONTACT','@Other_Manager')
    monkeypatch.setenv('RECRUITFLOW_REPLY_DELAY_MIN','4')
    monkeypatch.setenv('RECRUITFLOW_REPLY_DELAY_MAX','6')
    monkeypatch.setenv('RECRUITFLOW_REFERRAL_CONFIRMED','true')
    monkeypatch.setenv('RECRUITFLOW_VACANCY_ID','2')
    settings=Settings.load()
    assert settings.manager_contact=='@Other_Manager' and settings.vacancy_id==2
    assert settings.referral_confirmed and (settings.reply_delay_min,settings.reply_delay_max)==(4,6)


async def test_public_concurrent_rate_reservations(crm):
    q=Questionnaire(crm,(),chat_mode='public')
    gateway=SimpleNamespace(send=AsyncMock())
    h=TelegramDialogue(q,gateway,datetime.now(timezone.utc)-timedelta(seconds=1),clock=lambda:100,sleep=AsyncMock())
    h.replies.extend((100,cid) for cid in range(1000,1059))
    await asyncio.gather(*(h.handle(event(chat_id=cid,sender_id=cid,sender=types.User(id=cid),
        input_chat=types.InputPeerUser(cid,1))) for cid in range(42,52)))
    assert gateway.send.await_count==1 and len(h.replies)==60


async def test_delay_cancellation_releases_chat_lock(crm):
    started=asyncio.Event()
    async def sleep(seconds):
        started.set()
        await asyncio.Event().wait()
    h=TelegramDialogue(Questionnaire(crm,{42}),SimpleNamespace(send=AsyncMock()),
        datetime.now(timezone.utc)-timedelta(seconds=1),sleep=sleep)
    task=asyncio.create_task(h.handle(event()))
    await asyncio.wait_for(started.wait(),2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not h.chat_locks and h.pending==0
    h.gateway.send.assert_not_called()
