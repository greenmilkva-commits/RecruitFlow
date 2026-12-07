from datetime import datetime, timedelta, timezone
import asyncio

import pytest
import pytest_asyncio

from recruitflow.database import CRMDatabase
from recruitflow.service import CRM, TRANSITIONS, ValidationError, rows


@pytest_asyncio.fixture
async def crm(tmp_path):
    db=CRMDatabase(tmp_path/'crm.sqlite3')
    await db.open()
    crm=CRM(db)
    await crm.add_vacancy('Python Developer','Разработка','200 000 ₽','API')
    yield crm
    await db.close()


async def add(crm,**kwargs):
    return await crm.add_candidate(**dict(name='Анна Тестовая',vacancy_id=1,consent=True,**kwargs))


async def test_consent_required(crm):
    with pytest.raises(ValidationError,match='согласие'):
        await crm.add_candidate(name='Анна',vacancy_id=1)
    assert (await crm.stats())['total']==0


async def test_duplicates_normalized_email_and_telegram(crm):
    await add(crm,email=' TEST@example.test ',telegram_id=42)
    with pytest.raises(ValidationError,match='существует'):
        await add(crm,email='test@EXAMPLE.test')
    with pytest.raises(ValidationError,match='существует'):
        await add(crm,telegram_id=42)
    assert (await crm.stats())['total']==1


async def test_concurrent_duplicates(crm):
    results=await asyncio.gather(*(add(crm,email='same@example.test') for _ in range(8)),return_exceptions=True)
    assert sum(isinstance(x,int) for x in results)==1
    assert (await crm.stats())['total']==1


async def test_search_unicode_filters_and_sql(crm):
    cid=await add(crm,email='anna@example.test')
    assert len(await crm.candidates('анна'))==1
    assert len(await crm.candidates("' OR 1=1 --"))==0
    assert len(await crm.candidates('%'))==0
    assert len(await crm.candidates(status='offer'))==0
    await crm.change_status(cid,'screening')
    assert len(await crm.candidates(status='screening',vacancy='1'))==1


@pytest.mark.parametrize('old',list(TRANSITIONS))
async def test_all_status_transitions(crm,old):
    cid=await add(crm)
    for target in TRANSITIONS:
        async with crm.db.transaction() as conn:
            await conn.execute('UPDATE candidates SET status=? WHERE id=?',(old,cid))
        if target in TRANSITIONS[old]:
            await crm.change_status(cid,target)
            assert (await crm.candidate(cid))['status']==target
        else:
            with pytest.raises(ValidationError):
                await crm.change_status(cid,target)


async def test_interviews_time_overlap_and_terminal_status(crm):
    cid=await add(crm)
    start=datetime.now(timezone.utc)+timedelta(days=1)
    with pytest.raises(ValidationError):
        await crm.schedule(cid,start,45,'Офис')
    await crm.change_status(cid,'screening')
    with pytest.raises(ValidationError):
        await crm.schedule(cid,datetime.now(timezone.utc)-timedelta(days=1),45,'Офис')
    await crm.schedule(cid,start,45,'Офис')
    with pytest.raises(ValidationError,match='уже назначено'):
        await crm.schedule(cid,start+timedelta(minutes=20),30,'Онлайн')
    await crm.schedule(cid,start+timedelta(minutes=45),30,'Онлайн')
    await crm.change_status(cid,'rejected')
    assert all(x['status']=='cancelled' for x in await crm.interviews())


async def test_delete_cascades_every_personal_record(crm):
    cid=await add(crm,email='delete@example.test')
    await crm.comment(cid,'личный комментарий')
    await crm.change_status(cid,'screening')
    await crm.schedule(cid,datetime.now(timezone.utc)+timedelta(days=1),30,'Офис')
    await crm.delete_candidate(cid)
    async with crm.db.transaction() as conn:
        for table in ('candidates','comments','interviews','status_history'):
            assert not await rows(conn,f'SELECT * FROM {table}')


async def test_closed_vacancy_rejected_and_persistence(crm):
    await crm.vacancy_status(1,'closed')
    with pytest.raises(ValidationError,match='открытую'):
        await add(crm)
    await crm.vacancy_status(1,'open')
    cid=await add(crm)
    await crm.db.close()
    await crm.db.open()
    assert (await crm.candidate(cid))['name']=='Анна Тестовая'


async def test_statistics_from_real_records(crm):
    assert (await crm.stats())['total']==0
    cid=await add(crm)
    for status in ('screening','interview','offer','hired'):
        await crm.change_status(cid,status)
    stats=await crm.stats()
    assert stats['hired']==1 and stats['conversion']==100
    await crm.delete_candidate(cid)
    assert (await crm.stats())['conversion']==0
