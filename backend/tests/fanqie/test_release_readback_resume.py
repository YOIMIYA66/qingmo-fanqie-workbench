"""Resume interrupted readbacks without republishing or changing earlier receipts."""
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

from app.models.fanqie import FanqieConnection, FanqieQueueItem, FanqieWorkbench
from app.services import fanqie_release as release
from app.services import fanqie_workbench

pytestmark = pytest.mark.asyncio
ROOT = '/api/fanqie/projects/owned/release/reconcile'


async def setup_readbacks(factory, monkeypatch):
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        entries = []
        for n in range(1, 4):
            entries.append(dict(number=n, title=f'章节{n}', state='accepted_pending_readback',
                remote_id=str(100+n), content_sha256=release.body_hash(f'正文{n}')))
            db.add(FanqieQueueItem(project_id='owned', chapter_number=n, title=f'章节{n}',
                plan='', content=f'正文{n}', content_hash=entries[-1]['content_sha256'], status='submitted'))
        wb.state = {**wb.state, 'release': dict(book_id='123', book_name='测试小说', chapters=entries)}
        wb.mode, wb.run_status = 'release', 'completed'
        db.add(FanqieConnection(user_id='alice', encrypted_session='synthetic'))
        await db.commit()

    @asynccontextmanager
    async def page(_):
        yield object()

    monkeypatch.setattr(release, 'author_page', page)
    monkeypatch.setattr(release, 'snapshot', AsyncMock())
    monkeypatch.setattr(fanqie_workbench, 'session_factory', AsyncMock(return_value=factory))
    return entries


async def test_interrupted_readback_can_resume_and_default_still_reads_all(client, factory, monkeypatch):
    await setup_readbacks(factory, monkeypatch)

    async def first_attempt(page, book, entry, item, name):
        if entry['number'] == 2:
            raise ValueError('editor load timeout')
        return dict(state='verified', body_verified=True, verified_at='first-pass')

    monkeypatch.setattr(release, 'verify_entry', first_attempt)
    failed = await client.post(ROOT)
    assert failed.status_code == 400
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        first_receipt = deepcopy(wb.state['release']['chapters'][0])
        assert first_receipt['body_verified']
        assert wb.state['release']['chapters'][1]['state'] == 'accepted_pending_readback'

    checked = AsyncMock(return_value=dict(state='verified', body_verified=True, verified_at='resumed-pass'))
    monkeypatch.setattr(release, 'verify_entry', checked)
    resumed = await client.post(ROOT+'?start_chapter=2')
    assert resumed.status_code == 200 and resumed.json()['checked'] == 2
    assert [call.args[2]['number'] for call in checked.await_args_list] == [2, 3]
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        assert wb.state['release']['chapters'][0] == first_receipt
        assert all(e['body_verified'] for e in wb.state['release']['chapters'])
        assert [e['remote_id'] for e in wb.state['release']['chapters']] == ['101','102','103']
        assert wb.run_status == 'completed'

    checked.reset_mock()
    full = await client.post(ROOT)
    assert full.status_code == 200 and full.json()['checked'] == 3
    assert [call.args[2]['number'] for call in checked.await_args_list] == [1, 2, 3]


@pytest.mark.parametrize('start,status', [('0',422), ('-1',422), ('1.5',422), ('true',422), ('4',400)])
async def test_readback_resume_rejects_invalid_range_before_browser(client, factory, monkeypatch, start, status):
    await setup_readbacks(factory, monkeypatch)
    browser = Mock(side_effect=AssertionError('invalid range must not open browser'))
    monkeypatch.setattr(release, 'author_page', browser)
    response = await client.post(ROOT+'?start_chapter='+start)
    assert response.status_code == status
    browser.assert_not_called()


async def test_readback_resume_keeps_access_and_running_checks(client, factory, monkeypatch):
    await setup_readbacks(factory, monkeypatch)
    checked = AsyncMock()
    monkeypatch.setattr(release, 'verify_entry', checked)
    assert (await client.post(ROOT+'?start_chapter=2', headers={'x-test-user':'bob'})).status_code == 404
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, 'owned')
        wb.run_status = 'running'
        await db.commit()
    assert (await client.post(ROOT+'?start_chapter=2')).status_code == 409
    checked.assert_not_called()
