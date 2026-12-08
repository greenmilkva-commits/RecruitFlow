"""Browser-like HTML form requests, including host/port boundaries."""
from datetime import datetime, timedelta
import re

from fastapi.testclient import TestClient
import pytest

from recruitflow.config import Settings
from recruitflow.web import create_app

ORIGINS=[f'http://{host}:{port}' for host in ('localhost','127.0.0.1') for port in (8000,8001)]


def csrf(client,path):
    response=client.get(path)
    assert response.status_code==200
    # Regression: no-referrer makes browsers serialize form POST Origin as null.
    assert response.headers['referrer-policy']=='same-origin'
    return re.search(r'name="csrf" value="([^"]+)"',response.text).group(1)


@pytest.mark.parametrize('origin',ORIGINS)
def test_all_crm_forms_with_browser_origin(tmp_path,origin):
    with TestClient(create_app(Settings(tmp_path,demo=True)),base_url=origin) as client:
        token=csrf(client,'/simulator')
        def submit(path,**values):
            response=client.post(path,data={'csrf':token,**values},headers={
                'Origin':origin,'Referer':origin+'/simulator','Sec-Fetch-Site':'same-origin'})
            assert response.status_code==200, (path,response.text)
            return response
        assert 'Готовы?' in submit('/simulator',message='/anketa').text
        assert '1️⃣ Как вас зовут?' in submit('/simulator',message='да').text
        submit('/simulator',message='/stop')
        submit('/vacancies',title='Origin Test',department='QA')
        response=submit('/candidates',name='Тест Форм',vacancy_id='1',email='origin@example.test',consent='yes')
        candidate_id=int(str(response.url).rsplit('/',1)[1])
        submit(f'/candidates/{candidate_id}/status',status='screening')
        submit(f'/candidates/{candidate_id}/comments',text='Проверка HTML-формы')
        submit(f'/candidates/{candidate_id}/interviews',
               starts_at=(datetime.now()+timedelta(days=30)).strftime('%Y-%m-%dT%H:%M'),duration='30',location='Онлайн')
        submit('/interviews/3/status',status='done')
        submit('/vacancies/4/status',status='closed')
        submit(f'/candidates/{candidate_id}/delete',confirm='delete')
        submit('/logout')


@pytest.mark.parametrize('origin',ORIGINS)
def test_work_login_form_and_referer_fallback(tmp_path,origin):
    with TestClient(create_app(Settings(tmp_path)),base_url=origin) as client:
        token=csrf(client,'/login')
        response=client.post('/login',data={'csrf':token,'password':(tmp_path/'access-password.txt').read_text()},
            headers={'Origin':origin,'Referer':origin+'/login','Sec-Fetch-Site':'same-origin'})
        assert response.status_code==200 and response.url.path=='/'
        token=csrf(client,'/vacancies/new')
        # No Origin: a same-origin Referer plus valid CSRF token is accepted.
        response=client.post('/vacancies',data={'csrf':token,'title':'QA','department':'Tests'},
            headers={'Referer':origin+'/vacancies/new','Sec-Fetch-Site':'same-origin'})
        assert response.status_code==200


@pytest.mark.parametrize('headers',[
    {'Origin':'null'},
    {'Origin':'null','Referer':'http://localhost:8000/simulator'},
    {'Origin':''},
    {'Origin':'https://evil.example'},
    {'Origin':'http://localhost:8001'},
    {'Origin':'http://127.0.0.1:8000'},
    {'Origin':'https://localhost:8000'},
    {'Referer':'http://localhost:8001/simulator'},
    {'Referer':'https://evil.example/form'},
    {'Origin':'http://localhost:8000','Sec-Fetch-Site':'cross-site'},
])
def test_cross_origin_or_null_still_rejected(tmp_path,headers):
    with TestClient(create_app(Settings(tmp_path,demo=True)),base_url='http://localhost:8000') as client:
        token=csrf(client,'/simulator')
        response=client.post('/simulator',data={'csrf':token,'message':'/anketa'},headers=headers)
        assert response.status_code==403


@pytest.mark.parametrize('token',['','invalid'])
def test_same_origin_does_not_bypass_csrf_token(tmp_path,token):
    with TestClient(create_app(Settings(tmp_path,demo=True)),base_url='http://localhost:8000') as client:
        csrf(client,'/simulator')
        response=client.post('/simulator',data={'csrf':token,'message':'/anketa'},
            headers={'Origin':'http://localhost:8000','Referer':'http://localhost:8000/simulator'})
        assert response.status_code==403


def test_foreign_host_still_rejected(tmp_path):
    with TestClient(create_app(Settings(tmp_path,demo=True)),base_url='http://localhost:8000') as client:
        token=csrf(client,'/simulator')
        response=client.post('/simulator',data={'csrf':token,'message':'/anketa'},
            headers={'Host':'evil.example:8000','Origin':'http://evil.example:8000'})
        assert response.status_code==400
