from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from recruitflow.config import Settings
from test_mia_dialogue import ANSWERS
from recruitflow.web import create_app


@pytest.fixture
def web(tmp_path):
    app=create_app(Settings(tmp_path/'demo',demo=True))
    with TestClient(app) as client:
        yield client


def token(client,path='/candidates/new'):
    html=client.get(path).text
    return re.search(r'name="csrf" value="([^"]+)"',html).group(1)


@pytest.mark.parametrize('path',['/','/candidates','/candidates/new','/candidates/1','/vacancies','/vacancies/new','/interviews','/statistics','/settings','/simulator'])
def test_pages_render(web,path):
    response=web.get(path)
    assert response.status_code==200
    assert 'RecruitFlow' in response.text
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']


def test_csrf_origin_host_and_xss(web):
    assert web.post('/vacancies',data={'title':'bad'}).status_code==403
    csrf=token(web)
    data={'csrf':csrf,'title':'<script>alert(1)</script>','department':'Тест'}
    assert web.post('/vacancies',data=data,headers={'Origin':'https://evil.example'}).status_code==403
    assert web.get('/',headers={'Host':'evil.example'}).status_code==400
    response=web.post('/vacancies',data=data)
    assert response.status_code==200
    assert '<script>alert(1)</script>' not in response.text
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in response.text


def test_crud_http_with_validation_and_cascade(web):
    csrf=token(web)
    data={'csrf':csrf,'name':'HTTP Анна','email':'http@example.test','vacancy_id':'1','consent':'yes'}
    response=web.post('/candidates',data=data)
    assert response.status_code==200
    cid=int(str(response.url).rsplit('/',1)[1])
    assert web.post('/candidates',data=data).status_code==400
    assert web.post(f'/candidates/{cid}/status',data={'csrf':csrf,'status':'hired'}).status_code==400
    assert web.post(f'/candidates/{cid}/status',data={'csrf':csrf,'status':'screening'}).status_code==200
    assert web.post(f'/candidates/{cid}/comments',data={'csrf':csrf,'text':'Тестовый комментарий'}).status_code==200
    assert web.post(f'/candidates/{cid}/delete',data={'csrf':csrf}).status_code==400
    assert web.post(f'/candidates/{cid}/delete',data={'csrf':csrf,'confirm':'delete'}).status_code==200
    assert web.get(f'/candidates/{cid}').status_code==400


def test_work_mode_requires_login_and_is_empty(tmp_path):
    directory=tmp_path/'work'
    with TestClient(create_app(Settings(directory))) as client:
        response=client.get('/',follow_redirects=False)
        assert response.status_code==303 and response.headers['location']=='/login'
        csrf=token(client,'/login')
        response=client.post('/login',data={'csrf':csrf,'password':(directory/'access-password.txt').read_text()})
        assert response.status_code==200
        assert client.get('/api/stats').json()['total']==0
        assert client.get('/simulator').status_code==400


def test_simulator_creates_real_demo_record(web):
    csrf=token(web)
    for message in ['/anketa','Согласен',ANSWERS.replace('Анна Тестовая','Тест Песочницы'),'Подтверждаю']:
        response=web.post('/simulator',data={'csrf':csrf,'message':message})
        assert response.status_code==200
    assert 'Контакты: @Dmitry_Nilsen' in response.text
    assert 'Тест Песочницы' in web.get('/candidates?q=Тест').text
    assert web.get('/api/stats').json()['total']==9
    card=web.get('/candidates/9').text
    assert 'Бангкок, Таиланд, UTC+7' in card and 'Высшее, информатика' in card
    assert '1000 / 700 рублей' in card and 'https://example.test/bot' in card


def test_demo_seed_not_repeated(tmp_path):
    settings=Settings(tmp_path/'demo',demo=True)
    for _ in range(2):
        with TestClient(create_app(settings)) as client:
            assert client.get('/api/stats').json()['total']==8


def test_simulator_new_cookie_does_not_replay_old_message_id(web):
    csrf=token(web)
    web.post('/simulator',data={'csrf':csrf,'message':'Здравствуйте'})
    web.cookies.clear()
    csrf=token(web)
    response=web.post('/simulator',data={'csrf':csrf,'message':'да'})
    assert response.status_code==200
    assert web.app.state.simulator.drafts[900001].step=='answers'
