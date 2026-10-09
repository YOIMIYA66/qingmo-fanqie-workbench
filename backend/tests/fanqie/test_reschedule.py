from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta, time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.models.fanqie import FanqieWorkbench,FanqieQueueItem,FanqieConnection
from app.services import fanqie_reschedule as sched
from app.services.fanqie_schedule import BEIJING
from app.services.fanqie_release import body_hash

pytestmark=pytest.mark.asyncio
ROOT='/api/fanqie/projects/owned/release/reschedule'


async def test_three_when_fits_two_otherwise_exact_limit_and_order():
    current=datetime(2026,10,9,12,tzinfo=BEIJING)
    cs=[dict(number=n,words=w) for n,w in enumerate([3000,3000,4000,5500,4500,7000],9)]
    plan=sched.build_flexible_schedule(cs,current.date()+timedelta(days=1),current_time=current)
    assert [d['numbers'] for d in plan['days']]==[[9,10,11],[12,13],[14]]
    assert [d['words'] for d in plan['days']]==[10000,10000,7000]
    assert [c['number'] for c in plan['chapters']]==list(range(9,15))
    assert all(c['scheduled_at'].endswith('T08:00:00+08:00') for c in plan['chapters'])


@pytest.mark.parametrize('kind',['past','gap','duplicate','empty','invalid_words','too_long','monthly'])
async def test_plan_rejects_invalid_inputs(kind):
    current=datetime(2026,10,9,12,tzinfo=BEIJING);day=current.date()+timedelta(days=1)
    cs=[dict(number=1,words=3000),dict(number=2,words=3000)]
    kwargs={}
    if kind=='past':day=current.date()
    elif kind=='gap':cs[1]['number']=3
    elif kind=='duplicate':cs[1]['number']=1
    elif kind=='empty':cs=[]
    elif kind=='invalid_words':cs[0]['words']=True
    elif kind=='too_long':cs[0]['words']=10001
    elif kind=='monthly':kwargs['occupied_months']={'2026-10':249000}
    with pytest.raises(ValueError):sched.build_flexible_schedule(cs,day,current_time=current,**kwargs)


async def seed(factory,monkeypatch):
    first=(datetime.now(BEIJING)+timedelta(days=5)).date()
    base=datetime.combine(first,time(8),BEIJING)
    entries=[];rows=[]
    volume=dict(name='第一卷：测试',first=1,last=6,volume_id='55')
    remote_volume=dict(volume_name=volume['name'],volume_id='55',item_count=6)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        for n,words in enumerate([100,3000,3000,3000,5000,5000],1):
            text='文'*words;rid=str(1000+n)
            entry=dict(number=n,title=f'章节{n}',remote_id=rid,state='verified',body_verified=True,
                verified_at='original-body-check',content_sha256=body_hash(text),characters_including_punctuation=words,
                volume_id='55',volume_name=volume['name'],kind='replace_published' if n==1 else 'replace_scheduled')
            row=dict(pos=n,title=f'第{n}章 章节{n}',item_id=rid,volume_id='55',volume_name=volume['name'],
                word_number=words,display_status=1 if n==1 else 10,cant_modify_reason='',
                create_time=str(int((base-timedelta(days=6)).timestamp())),timer_time=None)
            if n>1:
                stamp=base+timedelta(days=(n-2)//2)
                entry.update(scheduled_at=stamp.isoformat(),timer_time=int(stamp.timestamp()),schedule_verified=True)
                row['timer_time']=str(entry['timer_time'])
            entries.append(entry);rows.append(row)
            db.add(FanqieQueueItem(project_id='owned',chapter_number=n,title=entry['title'],plan='',content=text,
                content_hash=entry['content_sha256'],status='submitted',remote_id=rid))
        wb.state={**wb.state,'release':dict(book_id='123',book_name='测试小说',chapters=entries,volumes=[volume])}
        wb.mode,wb.run_status='release','completed'
        db.add(FanqieConnection(user_id='alice',encrypted_session='synthetic'))
        await db.commit()
    page=SimpleNamespace(on=lambda *a:None)
    @asynccontextmanager
    async def author(_):yield page
    monkeypatch.setattr(sched,'author_page',author)
    monkeypatch.setattr(sched,'inventory',AsyncMock(side_effect=lambda *a:(deepcopy(rows),[remote_volume])))
    return first,rows,entries,remote_volume


async def prepare(client,first):
    response=await client.post(ROOT+'/prepare',json={'revision':0,'first_day':first.isoformat()})
    assert response.status_code==200,response.text
    return response.json()


async def test_prepare_is_read_only_keeps_published_ids_and_old_timers(client,factory,monkeypatch):
    first,rows,entries,_=await seed(factory,monkeypatch)
    before=deepcopy(rows)
    result=await prepare(client,first)
    assert result['changes']==2
    assert [d['numbers'] for d in result['days']]==[[2,3,4],[5,6]]
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.state['release']['chapters']==entries
        assert wb.state['release']['reschedule']['preserved_published']==[1]
    assert rows==before


async def install_dialog(factory,monkeypatch,rows,volumes,*,fail=False):
    values={}
    class Field:
        def __init__(self,key):self.key=key
        async def fill(self,v):values[self.key]=v
        async def press(self,k):pass
        async def input_value(self):return values[self.key]
    async def click(**kwargs):
        async with factory() as db:
            wb=await db.get(FanqieWorkbench,'owned')
            plan=wb.state['release']['reschedule']
            current=next(c for c in plan['chapters'] if c['state']!='verified')
            assert current['state']=='submission_started'
        if fail:raise RuntimeError('network outcome unknown')
        row=next(r for r in rows if r['pos']==current['number'])
        row['timer_time']=str(current['timer_time'])
    button=SimpleNamespace(count=AsyncMock(return_value=1),is_visible=AsyncMock(return_value=True),click=AsyncMock(side_effect=click))
    switch=SimpleNamespace(get_attribute=AsyncMock(return_value='true'))
    modal=SimpleNamespace(get_by_role=lambda role,**kw:button if role=='button' else switch,wait_for=AsyncMock())
    monkeypatch.setattr(sched,'open_timer_dialog',AsyncMock(return_value=(modal,Field('date'),Field('time'))))
    monkeypatch.setattr(sched,'adapter',lambda:SimpleNamespace(fetch_chapter_items=AsyncMock(side_effect=lambda *a:(deepcopy(rows),None,[volumes]))))
    return button


async def test_apply_changes_only_native_timer_and_preserves_body_receipt(client,factory,monkeypatch):
    first,rows,entries,volume=await seed(factory,monkeypatch)
    await prepare(client,first)
    button=await install_dialog(factory,monkeypatch,rows,volume)
    result=await client.post(ROOT+'/next',json={'revision':1,'authorize_schedule_change':True})
    assert result.status_code==200,result.text
    assert result.json()['number']==4
    button.click.assert_awaited_once()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned');after=wb.state['release']['chapters']
        assert after[0]==entries[0]
        for old,new in zip(entries,after):
            for k in ('remote_id','title','content_sha256','body_verified','verified_at','volume_id'):
                assert new[k]==old[k]
        assert after[3]['timer_time']==after[1]['timer_time']
        assert after[3]['schedule_history'][0]['timer_time']==entries[3]['timer_time']


async def test_unknown_write_never_retried_but_can_read_back_success(client,factory,monkeypatch):
    first,rows,entries,volume=await seed(factory,monkeypatch)
    await prepare(client,first)
    button=await install_dialog(factory,monkeypatch,rows,volume,fail=True)
    failed=await client.post(ROOT+'/next',json={'revision':1,'authorize_schedule_change':True})
    assert failed.status_code==400
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned');revision=wb.revision
        target=wb.state['release']['reschedule']['chapters'][2]
        assert target['state']=='uncertain'
    again=await client.post(ROOT+'/next',json={'revision':revision,'authorize_schedule_change':True})
    assert again.status_code==400
    button.click.assert_awaited_once()
    old=await client.post(ROOT+'/reconcile',json={'revision':revision})
    assert old.status_code==400
    rows[3]['timer_time']=str(target['timer_time'])
    recovered=await client.post(ROOT+'/reconcile',json={'revision':revision})
    assert recovered.status_code==200,recovered.text
    button.click.assert_awaited_once()


async def test_write_requires_authority_revision_and_owner(client,factory,monkeypatch):
    first,_,_,_=await seed(factory,monkeypatch)
    await prepare(client,first)
    assert (await client.post(ROOT+'/next',json={'revision':1})).status_code==400
    assert (await client.post(ROOT+'/next',json={'revision':99,'authorize_schedule_change':True})).status_code==409
    assert (await client.post(ROOT+'/next',json={'revision':1,'authorize_schedule_change':True},headers={'x-test-user':'bob'})).status_code==404
    blocked=await client.post('/api/fanqie/projects/owned/release/start',json={'revision':1,'authorize_submission':True})
    assert blocked.status_code==409


@pytest.mark.parametrize('drift',['published','body','timer','volume','missing'])
async def test_pre_submit_remote_drift_never_clicks(client,factory,monkeypatch,drift):
    first,rows,_,volume=await seed(factory,monkeypatch)
    await prepare(client,first)
    button=await install_dialog(factory,monkeypatch,rows,volume)
    if drift=='published':rows[3]['display_status']=1
    if drift=='body':rows[3]['word_number']+=1
    if drift=='timer':rows[3]['timer_time']='1'
    if drift=='volume':rows[3]['volume_id']='66'
    if drift=='missing':rows.pop()
    result=await client.post(ROOT+'/next',json={'revision':1,'authorize_schedule_change':True})
    assert result.status_code==400
    button.click.assert_not_awaited()
