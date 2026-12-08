import asyncio
from pathlib import Path

import pytest

from test_crm import crm
from recruitflow.questionnaire import Questionnaire
from recruitflow.dialog_state import DialogState
from recruitflow import conversation_rules as rules
from recruitflow.conversation_texts import MESSAGE_1, MESSAGE_2

ANSWERS="1. Анна Тестовая\n2. Бангкок, Таиланд, UTC+7\n3. Высшее, информатика\n4. Чтение\n5. Создавала API и ботов три года\n6. 1000 / 700 рублей\n7. https://example.test/bot"


def mia(crm,**kwargs):
    return Questionnaire(crm,{42},choose=lambda variants: variants[0],**kwargs)


async def receive(q,text,mid=None):
    return await q.receive(42,42,mid or q.state.get(42)['last_message']+1,text)


async def to_review(q):
    for text in ['Здравствуйте','Да, конечно','да',ANSWERS]:
        await receive(q,text)
    assert q.drafts[42].step=='confirm'


@pytest.mark.parametrize('text',['Привет','Добрый день','По поводу работы','Хочу устроиться','Любой текст','/anketa'])
async def test_any_new_text_starts_consent(crm,text):
    q=mia(crm)
    response=await receive(q,text)
    assert response==MESSAGE_1
    assert q.drafts[42].step=='ready' and not await crm.candidates()


@pytest.mark.parametrize('answer',sorted(rules.AGREE))
async def test_explicit_consent_variants(crm,answer):
    q=mia(crm)
    await receive(q,'Здравствуйте')
    await receive(q,'да')
    assert 'consent_at' not in q.drafts[42].values
    assert await receive(q,answer)==MESSAGE_2
    assert q.drafts[42].step=='answers'
    assert 'consent_at' in q.drafts[42].values and not await crm.candidates()


@pytest.mark.parametrize('answer',['да, но не согласен','я не хочу соглашаться','не уверен','может быть','да или нет','не подтверждаю'])
async def test_ambiguous_or_negative_never_grants_consent(crm,answer):
    q=mia(crm)
    await receive(q,'Здравствуйте')
    await receive(q,'да')
    assert await receive(q,answer)
    assert q.drafts[42].step=='consent'
    assert 'consent_at' not in q.drafts[42].values
    assert not await crm.candidates()


@pytest.mark.parametrize('answer',['нет','не хочу','не сейчас','передумал','не интересно','не согласна','прекратите общение','/stop'])
async def test_refusal_persists_without_personal_answers(crm,tmp_path,answer):
    path=tmp_path/'state.json'
    q=mia(crm,state=DialogState(path,'synthetic-key'))
    await receive(q,'Здравствуйте')
    await receive(q,answer)
    rebuilt=mia(crm,state=DialogState(path,'synthetic-key'))
    assert await receive(rebuilt,'Привет') is None
    assert not rebuilt.drafts and not await crm.candidates()
    assert await receive(rebuilt,'согласна')==MESSAGE_1
    assert rebuilt.drafts[42].step=='ready'  # consent must follow the renewed notice
    document=path.read_text()
    assert 'Здравствуйте' not in document and answer not in document
    assert all(set(v)=={'state','last_message'} for v in rebuilt.state.records.values())


@pytest.mark.parametrize('answer',['1000 / 700','1 000 / 700 рублей','70–50 USD','желаемая 1000, минимальная 700'])
async def test_salary_formats_preserved(crm,answer):
    q=mia(crm)
    await to_review(q)
    await receive(q,'исправить зарплату')
    await receive(q,ANSWERS.replace('1000 / 700 рублей',answer))
    assert q.drafts[42].step=='confirm' and q.drafts[42].values['salary']==answer


@pytest.mark.parametrize('answer',['много','0 / 700','не знаю','да','1000','9'*121])
async def test_invalid_salary_does_not_advance(crm,answer):
    q=mia(crm)
    await to_review(q)
    await receive(q,'исправить зарплату')
    await receive(q,ANSWERS.replace('1000 / 700 рублей',answer))
    assert q.drafts[42].step=='answers'


async def test_multiple_vacancies_require_explicit_selection(crm):
    await crm.add_vacancy('Python Analyst','Аналитика')
    q=mia(crm)
    assert 'Не могу подтвердить' in await receive(q,'Привет')
    assert not q.drafts
    selected=mia(crm,vacancy_id=2)
    assert await receive(selected,'Привет')==MESSAGE_1
    assert selected.drafts[42].values['vacancy_id']==2


async def test_repeat_and_edit_before_confirmation(crm):
    q=mia(crm)
    await to_review(q)
    before=dict(q.drafts[42].values)
    assert '1000 / 700 рублей' in await receive(q,'повторите вопрос')
    assert q.drafts[42].values==before
    await receive(q,'исправить')
    assert 'согласны' not in await receive(q,ANSWERS.replace('Анна Тестовая','Елена Тестовая'))
    assert q.drafts[42].step=='confirm'
    assert not await crm.candidates()
    assert 'передана рекрутеру' in await receive(q,'всё верно')
    assert (await crm.candidates())[0]['name']=='Елена Тестовая'


@pytest.mark.parametrize('answer',['не подтверждаю','всё верно, но не отправляйте','может быть','да или нет'])
async def test_no_final_confirmation_no_save(crm,answer):
    q=mia(crm)
    await to_review(q)
    await receive(q,answer)
    assert q.drafts[42].step=='confirm' and not await crm.candidates()


async def test_completion_restart_dedup_and_deletion(crm,tmp_path):
    path=tmp_path/'state.json'
    q=mia(crm,state=DialogState(path,'synthetic-key'))
    await to_review(q)
    assert 'передана рекрутеру' in await receive(q,'подтверждаю')
    final_id=q.state.get(42)['last_message']
    recreated=mia(crm,state=DialogState(path,'synthetic-key'))
    assert await receive(recreated,'подтверждаю',final_id) is None
    assert await receive(recreated,'Здравствуйте') is None
    assert 'уже есть' in await receive(recreated,'/anketa')
    assert len(await crm.candidates())==1
    cid=(await crm.candidates())[0]['id']
    await crm.delete_candidate(cid)
    assert await receive(recreated,'Здравствуйте') is None
    assert await receive(recreated,'хочу начать заново')==MESSAGE_1


async def test_human_request_before_consent_and_after_completion(crm):
    q=mia(crm)
    reply=await receive(q,'хочу поговорить с человеком')
    assert 'не отправлено' in reply and not await crm.candidates()
    assert await receive(q,'Привет') is None
    await receive(q,'/anketa')
    for text in ['согласна','да',ANSWERS,'подтверждаю']:
        await receive(q,text)
    reply=await receive(q,'можно поговорить с рекрутером?')
    assert 'отметила' in reply
    cid=(await crm.candidates())[0]['id']
    assert len((await crm.candidate(cid))['comments'])==1
    assert await receive(q,'хочу человека') is None
    assert len((await crm.candidate(cid))['comments'])==1


async def test_concurrent_event_reserves_once(crm):
    q=mia(crm)
    result=await asyncio.gather(*(receive(q,'Привет',1) for _ in range(8)))
    assert sum(value is not None for value in result)==1
    assert q.drafts[42].step=='ready'


async def test_restart_drops_draft_answers_requires_new_consent(crm,tmp_path):
    path=tmp_path/'state.json'
    q=mia(crm,state=DialogState(path,'synthetic-key'))
    for text in ['Привет','да','да',ANSWERS.replace('Анна Тестовая','Лидия Синтетическая')]:
        await receive(q,text)
    document=path.read_text()
    assert 'Лидия' not in document and 'опыт' not in document
    recreated=mia(crm,state=DialogState(path,'synthetic-key'))
    reply=await receive(recreated,'70000')
    assert 'не сохранила' in reply and recreated.drafts[42].step=='ready'
    assert not await crm.candidates()


async def test_save_error_retains_draft_and_does_not_claim_delivery(crm,monkeypatch):
    q=mia(crm)
    await to_review(q)
    original=crm.add_candidate
    async def broken(**kwargs):
        raise OSError('synthetic private payload')
    monkeypatch.setattr(crm,'add_candidate',broken)
    reply=await receive(q,'подтверждаю')
    assert 'Не получилось' in reply and 'private payload' not in reply
    assert q.drafts[42].step=='confirm' and not await crm.candidates()
    monkeypatch.setattr(crm,'add_candidate',original)
    assert 'передана рекрутеру' in await receive(q,'подтверждаю')


@pytest.mark.parametrize('text',['','   ',None])
async def test_empty_or_nontext_is_ignored(crm,text):
    q=mia(crm)
    assert await receive(q,text) is None
    assert not q.state.records


async def test_clarifying_question_without_punctuation_not_saved_as_answer(crm):
    q=mia(crm)
    for text in ['Привет','да','да']:
        await receive(q,text)
    reply=await receive(q,'Какие условия работы')
    assert 'пункт 1' in reply and q.drafts[42].step=='answers'
    assert 'experience' not in q.drafts[42].values
