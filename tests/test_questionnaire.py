import pytest

from test_crm import crm
from recruitflow.questionnaire import Questionnaire
from recruitflow.conversation_texts import CONSENT_VERSION


async def send(q,mid,text,**kwargs):
    return await q.receive(42,42,mid,text,**kwargs)


async def test_full_consent_confirmation_path(crm):
    q=Questionnaire(crm,{42})
    # v1.0: a greeting now starts consent; /anketa remains an explicit restart.
    assert 'автоматизированный' in await send(q,1,'Здравствуйте')
    assert 'автоматизированный' in await send(q,2,'/anketa')
    assert (await crm.stats())['total']==0
    for mid,text in enumerate(['Согласен','Анна Тестовая','1','5 лет Python','200 000 ₽'],3):
        assert await send(q,mid,text)
        assert (await crm.stats())['total']==0
    assert 'передана рекрутеру' in await send(q,8,'Подтверждаю')
    assert (await crm.stats())['total']==1
    row=(await crm.candidates())[0]
    assert row['telegram_id']==42 and row['consent_version']==CONSENT_VERSION
    assert await send(q,8,'Подтверждаю') is None
    assert await send(q,2,'/anketa') is None


@pytest.mark.parametrize('stop',['Нет','/stop','отмена'])
async def test_refusal_no_data_no_auto_replies(crm,stop):
    q=Questionnaire(crm,{42})
    await send(q,1,'/anketa')
    assert 'прекращены' in await send(q,2,stop)
    assert await send(q,3,'Анна') is None
    assert not q.drafts and not await crm.candidates()


async def test_cancel_after_consent_discards_draft(crm):
    q=Questionnaire(crm,{42})
    for mid,text in enumerate(['/anketa','Согласен','Анна','/stop'],1):
        await send(q,mid,text)
    assert not q.drafts and not await crm.candidates()


@pytest.mark.parametrize('kwargs',[{'incoming':False},{'private':False},{'forwarded':True}])
async def test_filtered_before_any_processing(crm,kwargs):
    q=Questionnaire(crm,{42})
    assert await send(q,1,'/anketa',**kwargs) is None
    assert await q.receive(99,99,1,'/anketa') is None
    assert await q.receive(42,99,1,'/anketa') is None
    assert not q.drafts


async def test_expiration_restart_and_duplicate_candidate(crm):
    clock=[0]
    q=Questionnaire(crm,{42},clock=lambda:clock[0])
    await send(q,1,'/anketa')
    clock[0]=1801
    assert 'согласия' in await send(q,2,'Согласен')
    assert not await crm.candidates()
    for mid,text in enumerate(['/anketa','Согласен','Анна','1','Опыт','200 000','Подтверждаю'],3):
        await send(q,mid,text)
    q=Questionnaire(crm,{42})
    assert 'уже есть' in await send(q,20,'/anketa')
    for mid,text in enumerate(['Согласен','Анна','1','Опыт','200 000','Подтверждаю'],21):
        assert await send(q,mid,text) is None
    assert len(await crm.candidates())==1


async def test_unknown_vacancy_and_closed_during_draft(crm):
    q=Questionnaire(crm,{42})
    for mid,text in enumerate(['/anketa','Согласен','Анна'],1):
        await send(q,mid,text)
    assert 'номер' in await send(q,4,'999')
    for mid,text in enumerate(['1','Опыт','200 000'],5):
        await send(q,mid,text)
    await crm.vacancy_status(1,'closed')
    assert 'открытых вакансий нет' in await send(q,8,'Подтверждаю')
    assert not await crm.candidates()
