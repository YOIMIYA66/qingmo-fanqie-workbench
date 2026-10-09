from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import pytest

from app.models.fanqie import FanqieConnection, FanqieQueueItem, FanqieWorkbench
from app.models.chapter import Chapter
from sqlalchemy import select
from app.services import fanqie_release as release

pytestmark = pytest.mark.asyncio
ROOT = '/api/fanqie/projects/owned'


async def seed(factory, state='accepted_pending_readback'):
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        wb.state = {**wb.state, 'release': {'book_id': '123', 'book_name': '测试小说', 'chapters': [
            {'number': 1, 'title': '新版', 'kind': 'replace_published', 'state': state,
             'remote_id': '987', 'content_sha256': release.body_hash('新正文')}], 'prepared_only': False}}
        wb.mode, wb.run_status = 'release', 'running'
        db.add(FanqieConnection(user_id='alice', encrypted_session='synthetic'))
        db.add(FanqieQueueItem(project_id='owned', chapter_number=1, title='新版', plan='', content='新正文',
                              content_hash=release.body_hash('新正文'), remote_id='987', status='submitted'))
        await db.commit()


async def test_accepted_receipt_never_enters_publishing_again(factory, monkeypatch):
    await seed(factory)
    browser = AsyncMock(side_effect=AssertionError('must not resubmit accepted chapter'))
    monkeypatch.setattr(release, 'author_page', browser)
    await release.process_release_next('owned', factory)
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        assert wb.run_status == 'completed'
        assert wb.state['release']['chapters'][0]['state'] == 'accepted_pending_readback'
    browser.assert_not_called()


@pytest.mark.parametrize('phase', ['submission_started', 'uncertain', 'rejected'])
async def test_uncertain_submission_stops_worker_and_cannot_be_started(client, factory, monkeypatch, phase):
    await seed(factory, phase)
    browser = AsyncMock(side_effect=AssertionError('must not retry'))
    monkeypatch.setattr(release, 'author_page', browser)
    await release.process_release_next('owned', factory)
    assert (await client.get(ROOT)).json()['run_status'] == 'paused'
    response = await client.post(ROOT+'/release/start', json={'revision': 0, 'authorize_submission': True})
    assert response.status_code == 409
    browser.assert_not_called()


async def test_review_latency_is_not_reported_as_publicly_replaced(monkeypatch):
    upstream = SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([
        {'item_id': '987', 'pos': 1, 'title': '第1章 旧标题', 'display_status': 1,
         'cant_modify_reason': '修改审核中'}], None, None)))
    monkeypatch.setattr(release, 'adapter', lambda: upstream)
    item = SimpleNamespace(chapter_number=1, title='新版')
    result = await release.verify_entry(None, '123', {'remote_id': '987', 'kind': 'replace_published'}, item)
    assert result['state'] == 'accepted_pending_readback'
    assert not result.get('body_verified')


async def test_wrong_schedule_is_not_accepted(monkeypatch):
    upstream = SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([
        {'item_id': '987', 'pos': 3, 'title': '第3章 新版', 'display_status': 1,
         'timer_time': 42, 'cant_modify_reason': '审核中'}], None, None)))
    monkeypatch.setattr(release, 'adapter', lambda: upstream)
    entry = {'remote_id': '987', 'kind': 'new_scheduled', 'number': 3, 'title': '新版',
             'scheduled_at': '2026-10-07T08:00:00+08:00', 'timer_time': 100}
    with pytest.raises(ValueError, match='schedule differs'):
        await release.verify_entry(None, '123', entry, SimpleNamespace(chapter_number=3, title='新版'))


async def test_release_mode_prevents_old_instant_publication_route(client, factory):
    await seed(factory)
    await client.post(ROOT+'/pause')
    response = await client.post(ROOT+'/run', json={'revision': 1, 'mode': 'submit', 'authorize_submission': True})
    assert response.status_code == 409 and '精修稿' in response.json()['detail']
    response = await client.post(ROOT+'/release/start', json={'revision': 1})
    assert response.status_code == 400


async def test_renderer_preserves_story_and_only_drops_separators():
    assert release.render_content(' 第一段\n\n---\n第二段\n***\n故事里的---保留 ') == '第一段\n第二段\n故事里的---保留'


async def seed_revision(factory, monkeypatch, *, drift=False):
    stamp = (datetime.now(release.BEIJING)+timedelta(days=2)).replace(hour=8, minute=0, second=0, microsecond=0)
    old, new = '贺说话。'*50, '贺思宁说话。'*50
    entries, rows = [], []
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        for n in range(1, 4):
            rid = str(980+n) if n < 3 else ''
            e = dict(number=n, title=f'标题{n}', kind='replace_published' if n==1 else 'new_scheduled',
                     state='verified' if n<3 else 'ready', remote_id=rid, content_sha256=release.body_hash(old))
            if n>1:
                e.update(scheduled_at=stamp.isoformat(), timer_time=int(stamp.timestamp()))
            if n<3:
                e.update(response={'code':0, 'remote_id':rid}, body_verified=True, submitted_at='old receipt')
                rows.append(dict(item_id=rid, pos=n, title=e['title'], timer_time=int(stamp.timestamp())))
            entries.append(e)
            db.add(Chapter(project_id='owned', chapter_number=n, title=e['title'], content=new))
            db.add(FanqieQueueItem(project_id='owned', chapter_number=n, title=e['title'], content=old,
                                  content_hash=e['content_sha256'], plan='', remote_id=rid, status='submitted' if n<3 else 'ready'))
        wb.state = {**wb.state, 'release':dict(book_id='123', book_name='测试小说', chapters=entries)}
        wb.run_status, wb.mode = 'paused', 'release'
        db.add(FanqieConnection(user_id='alice', encrypted_session='synthetic'))
        await db.commit()
    page = SimpleNamespace(goto=AsyncMock())
    @asynccontextmanager
    async def browser(*args):
        yield page
    monkeypatch.setattr(release, 'author_page', browser)
    monkeypatch.setattr(release, 'snapshot', AsyncMock(return_value=(rows, [], [f'https://fanqie.com/writer/123/publish/{980+n}/' for n in (1,2)])))
    monkeypatch.setattr(release, 'hydrate', AsyncMock())
    monkeypatch.setattr(release, 'read_editor', AsyncMock(side_effect=[
        {'title':'标题1','content':old}, {'title':'标题2','content':'外部变化' if drift else old}]))
    return entries, old, new


async def test_refresh_preserves_remote_ids_dates_receipts_and_is_idempotent(client, factory, monkeypatch):
    entries, old, new = await seed_revision(factory, monkeypatch)
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':0})
    assert response.status_code == 200, response.text
    assert response.json()['updated_chapters'] == [1,2,3]
    assert response.json()['replacements'] == [1,2]
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        current = wb.state['release']['chapters']
        assert wb.run_status == 'paused'
        for before, after in zip(entries, current):
            assert after['remote_id'] == before['remote_id']
            assert after.get('scheduled_at') == before.get('scheduled_at')
            assert after['state'] == 'ready' and not after.get('body_verified')
            assert 'response' not in after and 'submitted_at' not in after
            assert after['history'][0]['content'] == old
            assert after['history'][0].get('response') == before.get('response')
        assert current[1]['kind'] == 'replace_scheduled'
        items = (await db.execute(select(FanqieQueueItem))).scalars().all()
        assert all(i.content==new and i.content_hash==release.body_hash(new) for i in items)
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':1})
    assert response.json()['updated_chapters'] == []


async def test_refresh_remote_drift_rolls_back_all_snapshots(client, factory, monkeypatch):
    entries, old, new = await seed_revision(factory, monkeypatch, drift=True)
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':0})
    assert response.status_code == 400 and '计划以外' in response.text
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        assert wb.revision == 0 and wb.state['release']['chapters'] == entries
        assert all(i.content==old for i in (await db.execute(select(FanqieQueueItem))).scalars().all())


@pytest.mark.parametrize('state', ['running', 'completed'])
async def test_refresh_requires_pause(client, factory, monkeypatch, state):
    await seed_revision(factory, monkeypatch)
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        wb.run_status = state
        await db.commit()
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':0})
    assert response.status_code in (400,409)


@pytest.mark.parametrize('returned_body,expected', [('旧正文', 'accepted_pending_readback'), ('新正文','verified'), ('外部变化', 'error')])
async def test_same_title_revision_review_readback(monkeypatch, returned_body, expected):
    upstream = SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([
        {'item_id':'987','pos':1,'title':'标题','display_status':1}],None,None)))
    monkeypatch.setattr(release, 'adapter', lambda:upstream)
    links = SimpleNamespace(evaluate_all=AsyncMock(return_value=['https://fanqie.com/writer/123/publish/987/']))
    page = SimpleNamespace(locator=lambda _:links, goto=AsyncMock())
    monkeypatch.setattr(release, 'hydrate', AsyncMock())
    monkeypatch.setattr(release, 'read_editor', AsyncMock(return_value={'title':'标题','content':returned_body}))
    e = dict(kind='replace_published', remote_id='987', response={'code':0}, before={'title':'标题'},
             before_sha256=release.body_hash('旧正文'), content_sha256=release.body_hash('新正文'))
    item = SimpleNamespace(chapter_number=1, title='标题')
    if expected == 'error':
        with pytest.raises(ValueError, match='远端正文'):
            await release.verify_entry(page,'123',e,item)
    else:
        result = await release.verify_entry(page,'123',e,item)
        assert result['state']==expected
        assert bool(result.get('body_verified')) == (expected=='verified')


async def seed_executed_revision(factory, monkeypatch, *, evidence='valid'):
    entries, old, new = await seed_revision(factory, monkeypatch)
    stamp = (datetime.now(release.BEIJING)-timedelta(days=2)).replace(hour=8, minute=0, second=0, microsecond=0)
    entry = entries[1]
    entry.update(scheduled_at=stamp.isoformat(), timer_time=int(stamp.timestamp()), schedule_verified=True)
    row = release.snapshot.return_value[0][1]
    row.update(timer_time='', create_time=str(entry['timer_time']), display_status=1)
    if evidence == 'missing_prior':
        entry.pop('schedule_verified')
    elif evidence == 'wrong_time':
        row['create_time'] = str(entry['timer_time']+60)
    elif evidence == 'still_scheduled':
        row.update(display_status=2, timer_time=entry['timer_time'])
    elif evidence == 'wrong_position':
        row['pos'] = 9
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        wb.state = {**wb.state, 'release':{**wb.state['release'], 'chapters':entries}}
        await db.commit()
    return entries, old, new


async def test_refresh_executed_native_schedule_preserves_history_and_uses_published_revision(client, factory, monkeypatch):
    entries, old, new = await seed_executed_revision(factory, monkeypatch)
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':0})
    assert response.status_code == 200, response.text
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        revised = wb.state['release']['chapters'][1]
        assert revised['kind'] == 'replace_published'
        assert revised['schedule_verified'] and revised['schedule_executed'] and revised['publication_verified']
        assert revised['scheduled_at'] == entries[1]['scheduled_at']
        assert revised['timer_time'] == entries[1]['timer_time']
        assert revised['remote_id'] == entries[1]['remote_id']
        assert revised['history'][0]['response'] == entries[1]['response']
        assert revised['history'][0]['content'] == old
        assert revised['content_sha256'] == release.body_hash(new)
        assert revised['state'] == 'ready' and 'response' not in revised
        assert wb.state['release']['chapters'][2]['kind'] == 'new_scheduled'


@pytest.mark.parametrize('evidence', ['missing_prior', 'wrong_time', 'still_scheduled', 'wrong_position'])
async def test_refresh_elapsed_schedule_needs_live_execution_and_rolls_back(client, factory, monkeypatch, evidence):
    entries, old, _ = await seed_executed_revision(factory, monkeypatch, evidence=evidence)
    response = await client.post(ROOT+'/release/refresh-manuscript', json={'revision':0})
    assert response.status_code == 400, response.text
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        assert wb.revision == 0 and wb.state['release']['chapters'] == entries
        assert all(i.content == old for i in (await db.execute(select(FanqieQueueItem))).scalars().all())


async def executed_worker(factory, monkeypatch, *, drift_at_submit=False, future=False):
    old, new = '旧正文。'*50, '修改正文。'*50
    stamp = (datetime.now(release.BEIJING)+timedelta(days=2 if future else -2)).replace(hour=8,minute=0,second=0,microsecond=0)
    entry = dict(number=1,title='新版',kind='replace_scheduled' if future else 'replace_published',
                 state='ready',remote_id='987',content_sha256=release.body_hash(new),
                 before={'title':'新版','content':old},before_sha256=release.body_hash(old),
                 scheduled_at=stamp.isoformat(),timer_time=int(stamp.timestamp()),schedule_verified=True,
                 schedule_executed=not future)
    await seed(factory, 'ready')
    async with factory() as db:
        wb = await db.get(FanqieWorkbench,'owned')
        wb.state = {**wb.state,'release':{**wb.state['release'],'chapters':[entry]}}
        item = (await db.execute(select(FanqieQueueItem))).scalar_one()
        item.content,item.content_hash = new,entry['content_sha256']
        await db.commit()
    row = dict(item_id='987',pos=1,title='新版',display_status=2 if future else 1,
               timer_time=entry['timer_time'] if future else '',create_time=str(entry['timer_time']))
    links=['https://fanqie.com/writer/123/publish/987/']
    check_page=SimpleNamespace(close=AsyncMock())
    button=SimpleNamespace(count=AsyncMock(return_value=1),is_visible=AsyncMock(return_value=True),click=AsyncMock())
    response=SimpleNamespace(json=AsyncMock(return_value={'code':0,'data':{'item_id':'987'}}))
    @asynccontextmanager
    async def pending_response(*args,**kwargs):
        async def result(): return response
        yield SimpleNamespace(value=result())
    page=SimpleNamespace(goto=AsyncMock(),get_by_role=lambda *a,**k:button,
                         context=SimpleNamespace(new_page=AsyncMock(return_value=check_page)),
                         expect_response=pending_response)
    @asynccontextmanager
    async def browser(*args): yield page
    snapshot_calls=[]
    async def live_snapshot(p,*args,include_drafts=True):
        assert include_drafts is False
        snapshot_calls.append(p)
        current=deepcopy(row)
        if p is check_page and drift_at_submit:
            current['create_time']=str(entry['timer_time']+60)
        return [current],[],links
    upstream=SimpleNamespace(dismiss_overlays=AsyncMock(),dismiss_edit_hint=AsyncMock(),
                             _navigate_to_publish_settings=AsyncMock(),_check_daily_limit=AsyncMock())
    monkeypatch.setattr(release,'author_page',browser)
    monkeypatch.setattr(release,'snapshot',live_snapshot)
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    monkeypatch.setattr(release,'hydrate',AsyncMock())
    monkeypatch.setattr(release,'read_editor',AsyncMock(side_effect=[{'title':'新版','content':old},{'title':'新版','content':new}]))
    monkeypatch.setattr(release,'fill_verified_editor',AsyncMock())
    monkeypatch.setattr(release,'check_ai',AsyncMock())
    schedule=AsyncMock()
    monkeypatch.setattr(release,'configure_native_schedule',schedule)
    monkeypatch.setattr(release,'verify_entry',AsyncMock(return_value={'state':'verified','body_verified':True}))
    monkeypatch.setattr(release.asyncio,'sleep',AsyncMock())
    return entry,row,page,check_page,button,schedule,snapshot_calls


async def test_worker_rechecks_execution_then_revises_without_resetting_past_timer(factory,monkeypatch):
    entry,_,page,check_page,button,schedule,calls=await executed_worker(factory,monkeypatch)
    await release.process_release_next('owned',factory)
    schedule.assert_not_called()
    assert calls == [page,check_page]
    check_page.close.assert_awaited_once()
    button.click.assert_awaited_once()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        result=wb.state['release']['chapters'][0]
        assert result['state']=='verified'
        assert result['timer_time']==entry['timer_time'] and result['scheduled_at']==entry['scheduled_at']
        assert result['execution_checked_before_submission_at']


async def test_worker_does_not_submit_when_live_execution_changes_after_editor_fill(factory,monkeypatch):
    _,_,_,check_page,button,schedule,_=await executed_worker(factory,monkeypatch,drift_at_submit=True)
    await release.process_release_next('owned',factory)
    button.click.assert_not_called()
    schedule.assert_not_called()
    check_page.close.assert_awaited_once()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        result=wb.state['release']['chapters'][0]
        assert wb.run_status=='paused' and result['state']=='ready'
        assert 'submitted_at' not in result


@pytest.mark.parametrize('changed_row', [
    {'display_status':2,'timer_time':''}, {'pos':2}, {'title':'其他章节'}, {'item_id':'999'},
])
async def test_worker_cached_execution_flag_cannot_skip_live_schedule_evidence(factory,monkeypatch,changed_row):
    _,row,page,_,button,schedule,_=await executed_worker(factory,monkeypatch)
    row.update(changed_row)
    await release.process_release_next('owned',factory)
    page.goto.assert_not_called()
    button.click.assert_not_called()
    schedule.assert_not_called()


async def test_worker_future_replacement_still_configures_native_schedule(factory,monkeypatch):
    entry,_,page,_,button,schedule,calls=await executed_worker(factory,monkeypatch,future=True)
    await release.process_release_next('owned',factory)
    schedule.assert_awaited_once_with(page,datetime.fromisoformat(entry['scheduled_at']))
    assert calls==[page]
    button.click.assert_awaited_once()


async def test_executed_revision_readback_keeps_schedule_proof_while_body_is_in_review(monkeypatch):
    stamp=datetime.now(release.BEIJING)-timedelta(days=2)
    entry=dict(kind='replace_published',number=1,title='标题',remote_id='987',
               scheduled_at=stamp.isoformat(),timer_time=int(stamp.timestamp()),schedule_verified=True)
    row=dict(item_id='987',pos=1,title='标题',display_status=1,timer_time='',
             create_time=str(entry['timer_time']),cant_modify_reason='修改审核中')
    upstream=SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([row],None,None)))
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    result=await release.verify_entry(None,'123',entry,SimpleNamespace(chapter_number=1,title='标题'))
    assert result['state']=='accepted_pending_readback'
    assert result['schedule_executed'] and result['publication_verified']
    assert not result.get('body_verified')


async def test_refresh_executed_schedule_can_enter_start_route(client,factory,monkeypatch):
    await seed_executed_revision(factory,monkeypatch)
    refreshed=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0})
    assert refreshed.status_code==200,refreshed.text
    browser_calls=release.snapshot.await_count
    response=await client.post(ROOT+'/release/start',json={'revision':1,'authorize_submission':True})
    assert response.status_code==200,response.text
    assert release.snapshot.await_count==browser_calls  # Start admits work; worker owns fresh remote proof.
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.run_status=='running'
        entry=wb.state['release']['chapters'][1]
        assert entry['kind']=='replace_published' and entry['state']=='ready'
        assert entry['history'][0]['response']['code']==0


@pytest.mark.parametrize('corruption',[
    'new_scheduled','execution_only','missing_history','wrong_history_id','wrong_history_title',
    'missing_prior_schedule','missing_receipt','old_body_drift','before_body_drift',
    'different_publication_time','not_published','unverified_history','submitted_again',
])
async def test_start_expired_schedule_requires_complete_prepared_revision_evidence(client,factory,monkeypatch,corruption):
    await seed_executed_revision(factory,monkeypatch)
    refreshed=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0})
    assert refreshed.status_code==200,refreshed.text
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        e=state['release']['chapters'][1]
        if corruption=='new_scheduled': e['kind']='new_scheduled'
        elif corruption=='execution_only':
            e.pop('schedule_verified');e.pop('publication_verified')
        elif corruption=='missing_history': e.pop('history')
        elif corruption=='wrong_history_id': e['history'][-1]['remote_id']='999'
        elif corruption=='wrong_history_title': e['history'][-1]['title']='其他章节'
        elif corruption=='missing_prior_schedule': e['history'][-1].pop('schedule_verified')
        elif corruption=='missing_receipt': e['history'][-1].pop('response')
        elif corruption=='old_body_drift': e['history'][-1]['content']='错正文'
        elif corruption=='before_body_drift': e['before']['content']='错正文'
        elif corruption=='different_publication_time':
            e['published_at']=(datetime.fromisoformat(e['published_at'])+timedelta(minutes=1)).isoformat()
        elif corruption=='not_published': e['display_status']=2
        elif corruption=='unverified_history': e['history'][-1]['state']='ready'
        elif corruption=='submitted_again': e['submitted_at']='unreconciled attempt'
        wb.state=state
        await db.commit()
    response=await client.post(ROOT+'/release/start',json={'revision':1,'authorize_submission':True})
    assert response.status_code==409,response.text
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.run_status=='paused' and wb.revision==1


def editor_read_page(*,blocked=False):
    return SimpleNamespace(url='https://fanqie.com/writer/123/publish/981/',
                           goto=AsyncMock(return_value=None),evaluate=AsyncMock(return_value=blocked))


@pytest.mark.parametrize('stage',['navigation','hydrate'])
async def test_existing_editor_transient_loading_timeout_retries_read_once(monkeypatch,stage,caplog):
    page=editor_read_page()
    hydrate=AsyncMock()
    timeout=release.PlaywrightTimeoutError('Page.goto: Timeout 30000ms exceeded.')
    if stage=='navigation': page.goto.side_effect=[timeout,None]
    else: hydrate.side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.'),None]
    monkeypatch.setattr(release,'hydrate',hydrate)
    await release.open_existing_editor_for_read(page,page.url,37)
    assert page.goto.await_count==2
    assert hydrate.await_count==(1 if stage=='navigation' else 2)
    page.evaluate.assert_awaited_once()
    assert 'Chapter 37' in caplog.text and 'attempt 1' in caplog.text


async def test_existing_editor_second_timeout_names_chapter_and_stops(monkeypatch):
    page=editor_read_page()
    hydrate=AsyncMock(side_effect=release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.'))
    monkeypatch.setattr(release,'hydrate',hydrate)
    with pytest.raises(ValueError,match='第 57 章.*2 次'):
        await release.open_existing_editor_for_read(page,page.url,57)
    assert page.goto.await_count==2 and hydrate.await_count==2


@pytest.mark.parametrize('problem',[
    ValueError('hash drift'),release.PublisherError('captcha required'),
    RuntimeError('unknown failure'),release.PlaywrightTimeoutError('Locator.click: Timeout 30000ms exceeded.'),
])
async def test_existing_editor_non_loading_errors_never_retry(monkeypatch,problem):
    page=editor_read_page()
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=problem))
    with pytest.raises((ValueError,RuntimeError)):
        await release.open_existing_editor_for_read(page,page.url,37)
    assert page.goto.await_count==1
    page.evaluate.assert_not_called()


@pytest.mark.parametrize('barrier',['captcha','redirect','403'])
async def test_existing_editor_access_barrier_never_retries(monkeypatch,barrier):
    page=editor_read_page(blocked=barrier=='captcha')
    url=page.url
    if barrier=='redirect': page.url='https://fanqie.com/login'
    if barrier=='403': page.goto.return_value=SimpleNamespace(status=403)
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.')))
    with pytest.raises(ValueError,match='第 37 章.*未重试'):
        await release.open_existing_editor_for_read(page,url,37)
    assert page.goto.await_count==1


async def test_refresh_loading_retry_is_read_only_and_preserves_snapshot_checks(client,factory,monkeypatch):
    await seed_revision(factory,monkeypatch)
    page=editor_read_page()
    @asynccontextmanager
    async def browser(*args): yield page
    monkeypatch.setattr(release,'author_page',browser)
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.'),None,None]))
    fill=AsyncMock(side_effect=AssertionError('refresh must not fill'))
    monkeypatch.setattr(release,'fill_verified_editor',fill)
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0})
    assert response.status_code==200,response.text
    assert page.goto.await_count==3 and release.read_editor.await_count==2
    fill.assert_not_called()


async def test_refresh_repeated_timeout_rolls_back_every_snapshot(client,factory,monkeypatch):
    entries,old,_=await seed_revision(factory,monkeypatch)
    page=editor_read_page()
    page.url='https://fanqie.com/writer/123/publish/982/'
    @asynccontextmanager
    async def browser(*args): yield page
    monkeypatch.setattr(release,'author_page',browser)
    timeout=release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.')
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[None,timeout,timeout]))
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0})
    assert response.status_code==400 and '第 2 章' in response.text
    assert page.goto.await_count==3 and release.read_editor.await_count==1
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.revision==0 and wb.state['release']['chapters']==entries
        assert all(i.content==old for i in (await db.execute(select(FanqieQueueItem))).scalars().all())


async def test_verify_entry_loading_retry_only_reads_accepted_content(monkeypatch):
    page=editor_read_page()
    page.locator=lambda _:SimpleNamespace(evaluate_all=AsyncMock(return_value=[page.url]))
    upstream=SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([
        {'item_id':'981','pos':1,'title':'标题','display_status':1}],None,None)))
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.'),None]))
    monkeypatch.setattr(release,'read_editor',AsyncMock(return_value={'title':'标题','content':'新正文'}))
    fill=AsyncMock(side_effect=AssertionError('readback must not fill'))
    monkeypatch.setattr(release,'fill_verified_editor',fill)
    result=await release.verify_entry(page,'123',dict(remote_id='981',kind='replace_published',content_sha256=release.body_hash('新正文')),SimpleNamespace(chapter_number=1,title='标题'))
    assert result['state']=='verified' and page.goto.await_count==2
    fill.assert_not_called()


async def test_worker_loading_retry_precedes_single_fill_and_single_submit(factory,monkeypatch):
    _,_,page,_,button,_,_=await executed_worker(factory,monkeypatch)
    page.url='https://fanqie.com/writer/123/publish/987/'
    page.evaluate=AsyncMock(return_value=False)
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.'),None]))
    await release.process_release_next('owned',factory)
    assert page.goto.await_count==2
    release.fill_verified_editor.assert_awaited_once()
    button.click.assert_awaited_once()


async def test_worker_timeout_during_fill_does_not_reenter_read_retry(factory,monkeypatch):
    _,_,page,_,button,_,_=await executed_worker(factory,monkeypatch)
    release.fill_verified_editor.side_effect=release.PlaywrightTimeoutError('Locator.wait_for: Timeout 30000ms exceeded.')
    await release.process_release_next('owned',factory)
    assert page.goto.await_count==1
    release.fill_verified_editor.assert_awaited_once()
    button.click.assert_not_called()


async def login_recovery_pages(monkeypatch, *, books=None, challenge=False, denied=False):
    page=editor_read_page(blocked=challenge)
    url=page.url
    proof=SimpleNamespace(url='https://fanqie.com/main/writer/book-manage',
                          evaluate=AsyncMock(return_value=False),close=AsyncMock())
    def observe(event, callback):
        if denied: callback(SimpleNamespace(status=403))
    proof.on=observe
    page.context=SimpleNamespace(new_page=AsyncMock(return_value=proof))
    async def goto(*args,**kwargs):
        page.url='https://fanqie.com/main/writer/login' if page.goto.await_count==1 else url
    page.goto.side_effect=goto
    monkeypatch.setattr(release,'read_books',AsyncMock(return_value=books if books is not None else [{'book_id':'123','book_name':'目标书'}]))
    monkeypatch.setattr(release,'adapter',lambda:SimpleNamespace(BOOK_MANAGE_URL=proof.url))
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout'),None]))
    return page,proof,url


async def test_same_session_login_redirect_verified_once(monkeypatch,caplog):
    page,proof,url=await login_recovery_pages(monkeypatch)
    await release.open_existing_editor_for_read(page,url,13,'123','目标书')
    assert page.goto.await_count==2
    page.context.new_page.assert_awaited_once()
    release.read_books.assert_awaited_once_with(proof)
    proof.close.assert_awaited_once()
    assert 'same-session target access verified' in caplog.text
    assert 'https://' not in caplog.text


@pytest.mark.parametrize('failure',['missing','wrong_name','read_failure','challenge','403','proof_redirect','proof_challenge','no_identity'])
async def test_same_session_login_recovery_fails_closed(monkeypatch,failure):
    page,proof,url=await login_recovery_pages(monkeypatch,challenge=failure=='challenge',denied=failure=='403')
    if failure=='missing': release.read_books.return_value=[]
    if failure=='wrong_name': release.read_books.return_value=[{'book_id':'123','book_name':'其他书'}]
    if failure=='read_failure': release.read_books.side_effect=release.PublisherError('unavailable')
    if failure=='proof_redirect': proof.url='https://elsewhere.invalid/main/writer/book-manage'
    if failure=='proof_challenge': proof.evaluate.return_value=True
    with pytest.raises(ValueError,match='未重试'):
        await release.open_existing_editor_for_read(page,url,13,'123',None if failure=='no_identity' else '目标书')
    assert page.goto.await_count==1
    if failure in ('challenge','no_identity'): page.context.new_page.assert_not_called()
    else: proof.close.assert_awaited_once()


@pytest.mark.parametrize('redirect',['https://elsewhere.invalid/main/writer/login','https://fanqie.com/main/writer/other'])
async def test_login_recovery_rejects_wrong_origin_or_path(monkeypatch,redirect):
    page,proof,url=await login_recovery_pages(monkeypatch)
    async def goto(*args,**kwargs): page.url=redirect
    page.goto.side_effect=goto
    with pytest.raises(ValueError,match='跳转异常'):
        await release.open_existing_editor_for_read(page,url,13,'123','目标书')
    assert page.goto.await_count==1
    page.context.new_page.assert_not_called()


async def test_login_recovery_second_timeout_never_rechecks_or_retries(monkeypatch):
    page,proof,url=await login_recovery_pages(monkeypatch)
    release.hydrate.side_effect=release.PlaywrightTimeoutError('Locator.wait_for: Timeout')
    with pytest.raises(ValueError,match='2 次'):
        await release.open_existing_editor_for_read(page,url,13,'123','目标书')
    assert page.goto.await_count==2
    release.read_books.assert_awaited_once_with(proof)
    proof.close.assert_awaited_once()


async def test_worker_verified_login_recovery_fills_and_submits_only_once(factory,monkeypatch):
    _,_,page,_,button,_,_=await executed_worker(factory,monkeypatch)
    page.url='https://fanqie.com/main/writer/login'
    page.evaluate=AsyncMock(return_value=False)
    access=AsyncMock(return_value=True)
    monkeypatch.setattr(release,'verify_same_session_target_access',access)
    monkeypatch.setattr(release,'hydrate',AsyncMock(side_effect=[release.PlaywrightTimeoutError('Locator.wait_for: Timeout'),None]))
    await release.process_release_next('owned',factory)
    assert page.goto.await_count==2
    access.assert_awaited_once()
    assert access.call_args.args[2:] == ('123','测试小说')
    release.fill_verified_editor.assert_awaited_once()
    button.click.assert_awaited_once()


async def test_target_access_proof_rejects_intermediate_cross_host_document(monkeypatch):
    page,proof,url=await login_recovery_pages(monkeypatch)
    def observe(event,callback):
        callback(SimpleNamespace(status=200,url='https://elsewhere.invalid/redirect',request=SimpleNamespace(resource_type='document')))
    proof.on=observe
    with pytest.raises(ValueError,match='核验失败'):
        await release.open_existing_editor_for_read(page,url,13,'123','目标书')
    assert page.goto.await_count==1
    proof.close.assert_awaited_once()


@pytest.mark.parametrize('numbers',[[],[0],[-1],[1,1],[True],['1'],[1.5]])
async def test_refresh_batch_rejects_invalid_selection(client,factory,monkeypatch,numbers):
    await seed_revision(factory,monkeypatch)
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':numbers})
    assert response.status_code==422,response.text
    release.snapshot.assert_not_called()


async def test_refresh_batch_rejects_unknown_chapter(client,factory,monkeypatch):
    await seed_revision(factory,monkeypatch)
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[1,4]})
    assert response.status_code==400 and '不存在' in response.text
    release.snapshot.assert_not_called()


async def test_refresh_batches_preserve_unselected_entries_and_are_idempotent(client,factory,monkeypatch):
    entries,old,new=await seed_revision(factory,monkeypatch)
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[1]})
    assert response.status_code==200,response.text
    assert response.json()['updated_chapters']==[1]
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        first=deepcopy(wb.state['release']['chapters'][0])
        assert wb.state['release']['chapters'][1:]==entries[1:]
        items=(await db.execute(select(FanqieQueueItem).order_by(FanqieQueueItem.chapter_number))).scalars().all()
        assert [i.content for i in items]==[new,old,old]
        assert list(wb.state['release']['daily_characters'].values())==[2*len(old)]
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':1,'chapter_numbers':[1,2]})
    assert response.status_code==200,response.text
    assert response.json()['updated_chapters']==[2]
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.revision==2
        assert wb.state['release']['chapters'][0]==first
        assert wb.state['release']['chapters'][2]==entries[2]
        assert list(wb.state['release']['daily_characters'].values())==[len(new)+len(old)]
        assert list(wb.state['release']['monthly_characters'].values())==[len(new)+len(old)]
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':2,'chapter_numbers':[1,2]})
    assert response.json()['updated_chapters']==[] and response.json()['revision']==2
    assert release.read_editor.await_count==2


async def test_refresh_failed_second_batch_preserves_first_batch(client,factory,monkeypatch):
    entries,old,new=await seed_revision(factory,monkeypatch,drift=True)
    first=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[1]})
    assert first.status_code==200
    async with factory() as db:
        before=deepcopy((await db.get(FanqieWorkbench,'owned')).state)
    second=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':1,'chapter_numbers':[2,3]})
    assert second.status_code==400 and '计划以外' in second.text
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.revision==1 and wb.state==before
        items=(await db.execute(select(FanqieQueueItem).order_by(FanqieQueueItem.chapter_number))).scalars().all()
        assert [i.content for i in items]==[new,old,old]


async def test_refresh_batch_checks_unselected_snapshot_integrity(client,factory,monkeypatch):
    await seed_revision(factory,monkeypatch)
    async with factory() as db:
        item=(await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.chapter_number==3))).scalar_one()
        item.content='tampered snapshot'
        await db.commit()
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[1]})
    assert response.status_code==400 and '原发布快照' in response.text
    release.snapshot.assert_not_called()


async def test_refresh_batch_limits_use_unselected_old_body(client,factory,monkeypatch):
    _,old,new=await seed_revision(factory,monkeypatch)
    async with factory() as db:
        chapter=(await db.execute(select(Chapter).where(Chapter.chapter_number==3))).scalar_one()
        chapter.content='大'*10000
        await db.commit()
    release.read_editor.side_effect=None
    release.read_editor.return_value={'title':'标题2','content':old}
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[2]})
    assert response.status_code==200,response.text
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':1,'chapter_numbers':[3]})
    assert response.status_code==400 and '字数上限' in response.text


@pytest.mark.parametrize('include_drafts',[False,True])
async def test_snapshot_optional_drafts_preserves_identity_and_links(monkeypatch,include_drafts):
    page=SimpleNamespace(locator=lambda selector:SimpleNamespace(evaluate_all=AsyncMock(return_value=['editor-link'])))
    rows=[{'item_id':'987','pos':1}]
    upstream=SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=(rows,None,None)),
                             fetch_draft_list=AsyncMock(return_value=([{'item_id':'988'}],1)))
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    books=AsyncMock(return_value=[{'book_id':'123','book_name':'测试小说'}])
    monkeypatch.setattr(release,'read_books',books)
    result=await release.snapshot(page,'123','测试小说',include_drafts=include_drafts)
    assert result==(rows,[{'item_id':'988'}] if include_drafts else [],['editor-link'])
    books.assert_awaited_once_with(page)
    upstream.fetch_chapter_items.assert_awaited_once_with(page,'123')
    if include_drafts: upstream.fetch_draft_list.assert_awaited_once_with(page,'123')
    else: upstream.fetch_draft_list.assert_not_called()


async def test_snapshot_default_still_requires_complete_draft_list(monkeypatch):
    upstream=SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([],None,None)),
                             fetch_draft_list=AsyncMock(return_value=([],1)))
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    monkeypatch.setattr(release,'read_books',AsyncMock(return_value=[{'book_id':'123','book_name':'测试小说'}]))
    with pytest.raises(ValueError,match='草稿列表不完整'):
        await release.snapshot(None,'123','测试小说')
    upstream.fetch_draft_list.assert_awaited_once()


async def test_snapshot_without_drafts_still_checks_target_identity(monkeypatch):
    upstream=SimpleNamespace(fetch_chapter_items=AsyncMock(),fetch_draft_list=AsyncMock())
    monkeypatch.setattr(release,'adapter',lambda:upstream)
    monkeypatch.setattr(release,'read_books',AsyncMock(return_value=[{'book_id':'123','book_name':'其他书'}]))
    with pytest.raises(ValueError,match='不匹配'):
        await release.snapshot(None,'123','测试小说',include_drafts=False)
    upstream.fetch_chapter_items.assert_not_called()
    upstream.fetch_draft_list.assert_not_called()


@pytest.mark.parametrize('kind',['new_scheduled','replace_draft'])
async def test_worker_new_and_draft_paths_request_complete_draft_snapshot(factory,monkeypatch,kind):
    await seed(factory,'ready')
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        state['release']['chapters'][0]['kind']=kind
        wb.state=state
        await db.commit()
    @asynccontextmanager
    async def browser(*args): yield SimpleNamespace()
    monkeypatch.setattr(release,'author_page',browser)
    probe=AsyncMock(side_effect=ValueError('草稿列表不完整'))
    monkeypatch.setattr(release,'snapshot',probe)
    fill=AsyncMock()
    monkeypatch.setattr(release,'fill_verified_editor',fill)
    await release.process_release_next('owned',factory)
    probe.assert_awaited_once()
    assert probe.call_args.kwargs=={'include_drafts':True}
    fill.assert_not_called()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.run_status=='paused'


async def test_refresh_omits_unused_draft_navigation(client,factory,monkeypatch):
    await seed_revision(factory,monkeypatch)
    response=await client.post(ROOT+'/release/refresh-manuscript',json={'revision':0,'chapter_numbers':[1]})
    assert response.status_code==200,response.text
    assert release.snapshot.call_args.kwargs=={'include_drafts':False}


async def rejected_recovery_seed(factory,monkeypatch):
    entry,row,page,_,_,_,_=await executed_worker(factory,monkeypatch,future=True)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        e=state['release']['chapters'][0]
        e.update(state='rejected',response={'code':-3010,'remote_id':'','message':'平台拒绝说明'},submitted_at='2026-10-10T08:00:00+08:00',error='拒绝',history=[{'original':'manuscript evidence'}])
        wb.state=state
        wb.run_status='paused'
        await db.commit()
    return entry,row,page


async def test_explicit_rejected_recovery_preserves_attempt_and_stays_paused(client,factory,monkeypatch):
    entry,_,_=await rejected_recovery_seed(factory,monkeypatch)
    response=await client.post(ROOT+'/release/recover-rejected',json={'revision':0,'number':1,'authorize_retry':True})
    assert response.status_code==200,response.text
    assert response.json()['run_status']=='paused'
    release.fill_verified_editor.assert_not_called()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        e=wb.state['release']['chapters'][0]
        assert e['state']=='ready' and wb.run_status=='paused'
        assert e['history']==[{'original':'manuscript evidence'}]
        assert e['attempts'][0]['response']['code']==-3010
        assert e['attempts'][0]['submitted_at']=='2026-10-10T08:00:00+08:00'
        assert e['attempts'][0]['error']=='拒绝'
        assert 'response' not in e and 'submitted_at' not in e
        assert e['before_sha256']==entry['before_sha256'] and e['content_sha256']==entry['content_sha256']
    repeated=await client.post(ROOT+'/release/recover-rejected',json={'revision':1,'number':1,'authorize_retry':True})
    assert repeated.status_code==400


@pytest.mark.parametrize('change',[{'state':'uncertain'},{'state':'submission_started'},{'response':{'code':None}},
    {'response':{'code':0}},{'response':{'code':'-3010'}},{'remote_id':''},{'kind':'replace_draft'},
    {'before_sha256':'drift'},{'content_sha256':'drift'},{'response':{'code':-3010,'remote_id':'999'}}])
async def test_rejected_recovery_cannot_admit_unknown_or_corrupt_state(client,factory,monkeypatch,change):
    await rejected_recovery_seed(factory,monkeypatch)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        state['release']['chapters'][0].update(change)
        wb.state=state
        await db.commit()
    probe=AsyncMock(side_effect=AssertionError('must fail before remote access'))
    monkeypatch.setattr(release,'snapshot',probe)
    response=await client.post(ROOT+'/release/recover-rejected',json={'revision':0,'number':1,'authorize_retry':True})
    assert response.status_code==400,response.text
    probe.assert_not_called()


@pytest.mark.parametrize('body',['new','mixed'])
async def test_rejected_recovery_requires_full_original_body(client,factory,monkeypatch,body):
    entry,_,_=await rejected_recovery_seed(factory,monkeypatch)
    release.read_editor.side_effect=None
    release.read_editor.return_value={'title':entry['title'],'content':'修改正文。'*50 if body=='new' else '旧正文加漂移'}
    response=await client.post(ROOT+'/release/recover-rejected',json={'revision':0,'number':1,'authorize_retry':True})
    assert response.status_code==400 and '完整原正文' in response.text
    release.fill_verified_editor.assert_not_called()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.revision==0 and wb.state['release']['chapters'][0]['state']=='rejected'


async def test_rejected_recovery_requires_explicit_authorization(client,factory,monkeypatch):
    await rejected_recovery_seed(factory,monkeypatch)
    response=await client.post(ROOT+'/release/recover-rejected',json={'revision':0,'number':1})
    assert response.status_code==400 and '授权' in response.text
    release.read_editor.assert_not_called()


@pytest.mark.parametrize('code,state', [(-3010,'rejected'),(None,'uncertain'),(False,'uncertain')])
async def test_worker_records_rejection_message_but_missing_code_is_uncertain(factory,monkeypatch,code,state):
    _,_,page,_,_,_,_=await executed_worker(factory,monkeypatch,future=True)
    response=SimpleNamespace(json=AsyncMock(return_value={'code':code,'message':'明确说明 '+('甜'*350),'data':{'payload':'must not retain'}}))
    @asynccontextmanager
    async def pending_response(*args,**kwargs):
        async def result(): return response
        yield SimpleNamespace(value=result())
    page.expect_response=pending_response
    await release.process_release_next('owned',factory)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        e=wb.state['release']['chapters'][0]
        assert e['state']==state and wb.run_status=='paused'
        if state=='rejected':
            assert e['response']['message'].startswith('明确说明')
            assert len(e['response']['message'])==300
            assert set(e['response'])=={'code','remote_id','message'}
            assert '明确说明' in e['error']


@pytest.mark.parametrize('change',[{'pos':9},{'title':'其他标题'},{'cant_modify_reason':'审核中'},{'timer_time':42}])
async def test_rejected_recovery_stops_on_remote_identity_or_schedule_drift(client,factory,monkeypatch,change):
    _,row,_=await rejected_recovery_seed(factory,monkeypatch)
    row.update(change)
    response=await client.post(ROOT+'/release/recover-rejected',json={'revision':0,'number':1,'authorize_retry':True})
    assert response.status_code==400,response.text
    release.read_editor.assert_not_called()
    release.fill_verified_editor.assert_not_called()


async def scoped_worker_seed(factory,monkeypatch):
    entry,row,page,check,button,schedule,calls=await executed_worker(factory,monkeypatch,future=True)
    row['pos']=3
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        chosen=state['release']['chapters'][0]
        chosen['number']=3
        earlier=[dict(number=1,title='第一章',kind='replace_published',state='accepted_pending_readback',remote_id='985'),
                 dict(number=2,title='第二章',kind='replace_published',state='rejected',remote_id='986',response={'code':-3010},error='明确拒绝')]
        state['release']['chapters']=[*earlier,chosen]
        wb.state=state
        wb.run_status='paused'
        item=(await db.execute(select(FanqieQueueItem))).scalar_one()
        item.chapter_number=3
        await db.commit()
    return button,earlier


async def test_selected_existing_chapter_runs_without_touching_rejected_predecessor(client,factory,monkeypatch):
    button,earlier=await scoped_worker_seed(factory,monkeypatch)
    start=await client.post(ROOT+'/release/start',json={'revision':0,'authorize_submission':True,'chapter_numbers':[3]})
    assert start.status_code==200,start.text
    await release.process_release_next('owned',factory)
    button.click.assert_awaited_once()
    await release.process_release_next('owned',factory)
    button.click.assert_awaited_once()
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        entries=wb.state['release']['chapters']
        assert entries[:2]==earlier and [e['number'] for e in entries]==[1,2,3]
        assert entries[2]['state']=='verified'
        assert wb.run_status=='paused'
        assert wb.state['release']['active_chapter_numbers'] is None
        assert wb.state['release']['last_submission_scope']['chapter_numbers']==[3]
        revision=wb.revision
    default=await client.post(ROOT+'/release/start',json={'revision':revision,'authorize_submission':True})
    assert default.status_code==409 and '核对' in default.text


@pytest.mark.parametrize('numbers,code',[([2],409),([99],400),([],422),([3,3],422),([0],422)])
async def test_scoped_start_rejects_bad_selection(client,factory,monkeypatch,numbers,code):
    await scoped_worker_seed(factory,monkeypatch)
    response=await client.post(ROOT+'/release/start',json={'revision':0,'authorize_submission':True,'chapter_numbers':numbers})
    assert response.status_code==code,response.text


@pytest.mark.parametrize('kind',['new_scheduled','replace_draft'])
async def test_scoped_start_disallows_new_or_draft_chapters(client,factory,monkeypatch,kind):
    await scoped_worker_seed(factory,monkeypatch)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        state['release']['chapters'][2]['kind']=kind
        wb.state=state
        await db.commit()
    response=await client.post(ROOT+'/release/start',json={'revision':0,'authorize_submission':True,'chapter_numbers':[3]})
    assert response.status_code==400 and '正文替换' in response.text


async def test_scoped_start_still_requires_auth_revision_and_elapsed_schedule_proof(client,factory,monkeypatch):
    await scoped_worker_seed(factory,monkeypatch)
    for body,code in [({'revision':0,'chapter_numbers':[3]},400),
                      ({'revision':99,'chapter_numbers':[3],'authorize_submission':True},409)]:
        response=await client.post(ROOT+'/release/start',json=body)
        assert response.status_code==code,response.text
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        state['release']['chapters'][2]['scheduled_at']=(datetime.now(release.BEIJING)-timedelta(days=1)).isoformat()
        wb.state=state
        await db.commit()
    response=await client.post(ROOT+'/release/start',json={'revision':0,'authorize_submission':True,'chapter_numbers':[3]})
    assert response.status_code==409 and '过期' in response.text


async def test_default_start_clears_old_scope_and_keeps_full_queue_gate(client,factory,monkeypatch):
    await scoped_worker_seed(factory,monkeypatch)
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        state=deepcopy(wb.state)
        state['release']['active_chapter_numbers']=[3]
        state['release']['chapters'][1].update(state='verified',error='')
        wb.state=state
        await db.commit()
    response=await client.post(ROOT+'/release/start',json={'revision':0,'authorize_submission':True})
    assert response.status_code==200,response.text
    async with factory() as db:
        wb=await db.get(FanqieWorkbench,'owned')
        assert wb.state['release']['active_chapter_numbers'] is None


def accepted_executed_pending_fixture(monkeypatch):
    stamp=datetime.now(release.BEIJING)-timedelta(days=2)
    entry=dict(number=3,title='标题',kind='replace_published',remote_id='987',scheduled_at=stamp.isoformat(),
               timer_time=int(stamp.timestamp()),schedule_verified=True,schedule_executed=True,publication_verified=True,
               response={'code':0,'remote_id':'987'},content_sha256=release.body_hash('新版正文'))
    row=dict(item_id='987',pos=3,title='标题',timer_time='',create_time=str(entry['timer_time']),display_status=99)
    monkeypatch.setattr(release,'adapter',lambda:SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([row],None,None))))
    return entry,row,SimpleNamespace(chapter_number=3,title='标题')


async def test_accepted_executed_schedule_transient_status_only_returns_pending(monkeypatch):
    entry,row,item=accepted_executed_pending_fixture(monkeypatch)
    result=await release.verify_entry(None,'123',entry,item,'测试小说')
    assert result['state']=='accepted_pending_readback'
    assert result['schedule_readback_pending'] is True and result['body_verified'] is False
    assert not any(k in result for k in ('verified_at','published_at','schedule_verified','publication_verified','schedule_executed'))


@pytest.mark.parametrize('change',[{'response':{'code':None,'remote_id':'987'}},{'response':{'code':0,'remote_id':'999'}},
    {'response':{'code':-3010,'remote_id':'987'}},{'kind':'replace_scheduled'},
    {'schedule_verified':False},{'schedule_executed':False},{'publication_verified':False}])
async def test_schedule_status_pending_requires_exact_accepted_historical_proof(monkeypatch,change):
    entry,row,item=accepted_executed_pending_fixture(monkeypatch)
    entry.update(change)
    with pytest.raises(ValueError):
        await release.verify_entry(None,'123',entry,item,'测试小说')


@pytest.mark.parametrize('change',[{'create_time':'1'},{'create_time':''},{'timer_time':42},{'item_id':'999'},{'pos':2}])
async def test_schedule_status_pending_rejects_conflicting_live_evidence(monkeypatch,change):
    entry,row,item=accepted_executed_pending_fixture(monkeypatch)
    row.update(change)
    with pytest.raises(ValueError):
        await release.verify_entry(None,'123',entry,item,'测试小说')


async def test_schedule_pending_clears_only_with_normal_final_schedule_and_body_readback(monkeypatch):
    entry,row,item=accepted_executed_pending_fixture(monkeypatch)
    entry['schedule_readback_pending']=True
    row['display_status']=1
    url='https://fanqie.com/writer/123/publish/987/'
    page=SimpleNamespace(goto=AsyncMock(),locator=lambda _:SimpleNamespace(evaluate_all=AsyncMock(return_value=[url])))
    monkeypatch.setattr(release,'hydrate',AsyncMock())
    monkeypatch.setattr(release,'read_editor',AsyncMock(return_value={'title':'标题','content':'新版正文'}))
    result=await release.verify_entry(page,'123',entry,item,'测试小说')
    assert result['state']=='verified' and result['body_verified']
    assert result['schedule_readback_pending'] is False
    assert result['publication_verified'] and result['schedule_executed'] and result['verified_at']
    release.read_editor.assert_awaited_once_with(page)
