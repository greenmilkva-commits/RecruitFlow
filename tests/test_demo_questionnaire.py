from html import unescape
import re

import pytest

from test_web import web, token
from test_crm import crm
from test_mia_dialogue import ANSWERS, receive
from recruitflow.conversation_texts import MESSAGE_1, MESSAGE_2, MESSAGE_3
from recruitflow.questionnaire import Questionnaire


@pytest.mark.parametrize('ready',['Да','Готов','Готова','Да, готов!'])
def test_demo_exact_messages_without_consent(web,ready):
    csrf=token(web)
    def send(text):
        response=web.post('/simulator',data={'csrf':csrf,'message':text})
        assert response.status_code==200
        return unescape(re.search(r'<div class="chat-reply preserve" role="status">(.*?)</div>',
                                  response.text,re.S).group(1))
    assert send('Здравствуйте')==MESSAGE_1
    assert send(ready)==MESSAGE_2
    assert web.app.state.simulator.drafts[900001].step=='answers'
    assert web.get('/api/stats').json()['total']==8
    send(ANSWERS)
    assert web.get('/api/stats').json()['total']==8
    assert send('Подтверждаю')==MESSAGE_3
    assert web.get('/api/stats').json()['total']==9
    card=web.get('/candidates/9').text
    assert 'Демонстрационные данные' in card
    assert 'demo-fictional-no-personal-consent' in card


async def test_work_mode_still_requires_separate_consent(crm):
    q=Questionnaire(crm,{42})
    assert await receive(q,'Привет')==MESSAGE_1
    reply=await receive(q,'Да')
    assert reply!=MESSAGE_2 and 'хранение' in reply
    assert q.drafts[42].step=='consent'
    assert 'consent_at' not in q.drafts[42].values
    await receive(q,ANSWERS)
    assert q.drafts[42].step=='consent' and not await crm.candidates()
    assert await receive(q,'Согласна')==MESSAGE_2
