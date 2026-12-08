import pytest

from test_crm import crm
from test_mia_dialogue import ANSWERS, receive
from recruitflow.conversation_texts import MESSAGE_2, MESSAGE_3
from recruitflow.dialog_state import DialogState
from recruitflow.numbered_answers import parse_answers
from recruitflow.questionnaire import Questionnaire


@pytest.mark.parametrize('marker',[' ','. ',') ',': ','️⃣ '])
@pytest.mark.parametrize('rates',['1000 700','1000, 700','1000 и 700','1000/700','1000–700','желаемая 1000 минимальная 700','минимальная 700, желаемая 1000'])
def test_numbering_and_rates_without_currency(marker,rates):
    text=ANSWERS.replace('Анна Тестовая','Влад').replace('1000 / 700 рублей',rates)
    for number in range(1,8):
        text=text.replace(f'{number}. ',f'{number}{marker}')
    parsed=parse_answers(text)
    assert parsed['name']=='Влад'
    assert parsed['desired_rate']=='1000' and parsed['minimum_rate']=='700'


def test_unumbered_lines_and_friendly_intro():
    text=ANSWERS
    for number in range(1,8):
        text=text.replace(f'{number}. ','')
    assert parse_answers(text)['name']=='Анна Тестовая'
    assert parse_answers('Здравствуйте! Вот мои ответы:\n'+ANSWERS)['name']=='Анна Тестовая'


async def ready(crm,**kwargs):
    q=Questionnaire(crm,(),chat_mode='public',demo=True,auto_confirm=True,**kwargs)
    await receive(q,'Привет')
    assert await receive(q,'Готов')==MESSAGE_2
    return q


@pytest.mark.parametrize('correction',['1000 700','6 1000 700','6. 1000 и 700','6) 1000/700','6: 1000, 700'])
async def test_only_invalid_rate_is_requested_and_other_answers_preserved(crm,correction):
    q=await ready(crm)
    reply=await receive(q,ANSWERS.replace('1000 / 700 рублей','не определился'))
    assert 'пункт 6' in reply and 'всю' not in reply
    draft=q.drafts[42]
    assert set(draft.answer_parts)=={1,2,3,4,5,7}
    assert not await crm.candidates()
    assert await receive(q,correction)==MESSAGE_3
    candidate=(await crm.candidates())[0]
    assert candidate['name']=='Анна Тестовая'
    assert candidate['experience']=='Создавала API и ботов три года'
    assert (await crm.candidate(candidate['id']))['answers']['minimum_rate']=='700'


async def test_multiple_errors_repaired_independently(crm):
    q=await ready(crm)
    text=ANSWERS.replace('Анна Тестовая','123').replace('1000 / 700 рублей','много')
    assert 'пункт 1' in await receive(q,text)
    assert 'пункт 6' in await receive(q,'Влад')
    assert 'пункт 6' in await receive(q,'повторите вопрос')
    assert await receive(q,'1000 700')==MESSAGE_3
    assert (await crm.candidates())[0]['name']=='Влад'


async def test_missing_portfolio_can_be_answered_no(crm):
    q=await ready(crm)
    assert 'пункт 7' in await receive(q,ANSWERS.split('\n7.')[0])
    assert await receive(q,'нет')==MESSAGE_3
    candidate=(await crm.candidates())[0]
    assert (await crm.candidate(candidate['id']))['answers']['portfolio']=='нет'


async def test_partial_messages_and_duplicate_event_keep_correct_fields(crm):
    q=await ready(crm)
    assert 'пункт 2' in await receive(q,'1 Влад')
    assert 'пункт 3' in await receive(q,'2 Москва UTC+3\n5 Создавал ботов\n6 1000 700\n7 нет')
    last=q.state.get(42)['last_message']
    assert await q.receive(42,42,last,'1 Другое имя') is None
    assert await receive(q,'Высшее, информатика')==MESSAGE_3
    assert (await crm.candidates())[0]['name']=='Влад'


async def test_incomplete_real_flow_still_requires_consent_and_confirmation(crm):
    q=Questionnaire(crm,{42})
    await receive(q,'Привет')
    await receive(q,'да')
    await receive(q,ANSWERS)
    assert q.drafts[42].step=='consent'
    await receive(q,'да')
    assert 'пункт 6' in await receive(q,ANSWERS.replace('1000 / 700 рублей','много'))
    await receive(q,'1000 700')
    assert q.drafts[42].step=='confirm' and not await crm.candidates()
    await receive(q,'подтверждаю')
    assert len(await crm.candidates())==1


async def test_partial_public_demo_has_no_personal_data_on_disk(crm,tmp_path):
    path=tmp_path/'state.json'
    q=await ready(crm,synthetic=True,state=DialogState(path,'synthetic-test-key'))
    assert await receive(q,ANSWERS.replace('1000 / 700 рублей','много'))==MESSAGE_3
    assert not q.drafts
    assert 'Анна' not in path.read_text()
    candidates=await crm.candidates()
    assert len(candidates)==1
    candidate=candidates[0]
    assert candidate['name']=='Демо-кандидат'
    assert candidate['telegram_id'] is None
    saved=await crm.candidate(candidate['id'])
    assert 'Анна' not in str(saved)
    assert saved['answers']['minimum_rate']=='700'


async def test_stop_discards_retained_parts(crm):
    q=await ready(crm)
    await receive(q,ANSWERS.replace('1000 / 700 рублей','много'))
    await receive(q,'/stop')
    assert not q.drafts and not await crm.candidates()
    assert await receive(q,'1000 700') is None
