import re
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from recruitflow.config import Settings
from recruitflow.web import create_app


def csrf(client,path='/login'):
    return re.search(r'name="csrf" value="([^"]+)"',client.get(path).text).group(1)


def test_empty_existing_signing_key_fails_closed(tmp_path):
    (tmp_path/'web.key').write_text('')
    with pytest.raises(ValueError):
        create_app(Settings(tmp_path))
    assert (tmp_path/'web.key').read_text()==''  # no silent overwrite of existing keys


def test_invalid_unicode_csrf_is_403_not_500(tmp_path):
    with TestClient(create_app(Settings(tmp_path,demo=True))) as client:
        csrf(client,'/simulator')
        assert client.post('/simulator',data={'csrf':'неверный🔒','message':'привет'}).status_code==403


def test_login_rate_limit_and_session_tampering(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        token=csrf(client)
        for _ in range(10):
            assert client.post('/login',data={'csrf':token,'password':'wrong'}).status_code==400
        assert client.post('/login',data={'csrf':token,'password':'wrong'}).status_code==429
        client.cookies.set('recruitflow_work','forged',domain='testserver.local',path='/')
        response=client.get('/api/stats',follow_redirects=False)
        assert response.status_code==303


def test_demo_work_cookies_and_databases_are_isolated(tmp_path):
    with TestClient(create_app(Settings(tmp_path/'demo',demo=True))) as demo:
        demo.get('/')
        assert 'recruitflow_demo' in demo.cookies
        with TestClient(create_app(Settings(tmp_path/'work'))) as work:
            token=csrf(work)
            assert 'recruitflow_work' in work.cookies
            work.cookies.set('recruitflow_demo',demo.cookies.get('recruitflow_demo'))
            assert work.get('/api/stats',follow_redirects=False).status_code==303
            password=(tmp_path/'work'/'access-password.txt').read_text()
            work.post('/login',data={'csrf':token,'password':password})
            assert work.get('/api/stats').json()['total']==0
            assert demo.get('/api/stats').json()['total']==8


def test_secret_data_is_not_served_by_static_mount(tmp_path):
    secret='synthetic-sensitive-test-value'
    (tmp_path/'private.txt').write_text(secret)
    with TestClient(create_app(Settings(tmp_path,demo=True))) as client:
        for path in ['/data/private.txt','/static/../private.txt','/static/%2e%2e/private.txt']:
            response=client.get(path)
            assert secret not in response.text and response.status_code in (400,404)


def test_instance_lock_across_real_processes(tmp_path):
    from userbot.instance_lock import InstanceLock
    lock=tmp_path/'instance.lock'
    source='''
import sys
from pathlib import Path
from userbot.instance_lock import InstanceLock
from userbot.config import ConfigError
try:
    with InstanceLock(Path(sys.argv[1])):
        print('acquired')
except ConfigError:
    print('locked')
'''
    with InstanceLock(lock):
        result=subprocess.run([sys.executable,'-B','-c',source,str(lock)],capture_output=True,text=True,timeout=10)
        assert result.returncode==0 and result.stdout.strip()=='locked'
    result=subprocess.run([sys.executable,'-B','-c',source,str(lock)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0 and result.stdout.strip()=='acquired'


def test_demo_and_empty_allowlist_cannot_enable_telegram(monkeypatch,tmp_path):
    monkeypatch.setenv('RECRUITFLOW_CHAT_MODE','test')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS','')
    with pytest.raises(ValueError):
        Settings.load(telegram=True)
    monkeypatch.setenv('RECRUITFLOW_TEST_CHATS','42')
    with pytest.raises(ValueError):
        Settings.load(demo=True,telegram=True)
