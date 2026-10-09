"""Release an existing finished manuscript through the workbench worker.

Snapshots and receipts live in the workbench database. A started submission is
never automatically repeated, including across process restarts.
"""
import asyncio
from copy import deepcopy
from datetime import datetime
import hashlib
import logging
import re
from urllib.parse import urlsplit

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from sqlalchemy import select

from app.models.chapter import Chapter
from app.models.fanqie import FanqieConnection, FanqieQueueItem, FanqieWorkbench
from app.models.project import Project
from app.services.fanqie_editor import fill_verified_editor, read_editor
from app.services.fanqie_publisher import PublisherError, adapter, author_page, read_books, receipt
from app.services.fanqie_schedule import BEIJING, build_schedule, normalize_editor_text, configure_native_schedule, verified_schedule_receipt
from app.services.fanqie_volumes import select_management_volume, verify_chapter_volume, finish_editor_guide, select_editor_volume, ensure_native_volume, apply_volume_mapping

logger = logging.getLogger(__name__)

def now():
    return datetime.now(BEIJING).isoformat()


def render_content(content):
    return '\n'.join(line.strip() for line in content.splitlines()
                     if line.strip() and not re.fullmatch(r'(?:---+|\*\*\*+|___+)', line.strip()))


def body_hash(content):
    return hashlib.sha256(normalize_editor_text(content).encode()).hexdigest()


def clean_title(value):
    return re.sub(r'^第\s*\d+\s*章\s*', '', value).strip()


async def hydrate(page):
    await page.locator('.ProseMirror[spellcheck="false"]').wait_for(state='visible', timeout=30000)
    await finish_editor_guide(page)
    await adapter().dismiss_edit_hint(page)
    await page.wait_for_function('''() => {
        const e=document.querySelector('.ProseMirror[spellcheck="false"]');
        const t=document.querySelector('input[placeholder="请输入标题"]');
        return e?.innerText.length>100 && t?.value.trim().length>0;
    }''', timeout=30000)


ACCESS_CHALLENGE_JS = '''() => {
    const visible = e => !!(e.getBoundingClientRect().width && e.getBoundingClientRect().height);
    const challenge = [...document.querySelectorAll(
        '[class*="captcha"],iframe[src*="captcha"],[class*="verify-slider"]')].some(visible);
    return challenge || /安全验证|滑块验证|拖动滑块|请完成验证|无权访问|没有权限|权限不足|暂无权限|访问受限|操作过于频繁/.test(document.body?.innerText || '');
}'''


async def verify_same_session_target_access(page, target, book_id, book_name):
    """Read a fresh work list in the existing context; never change login state."""
    if not book_id or not book_name:
        return False
    check_page = await page.context.new_page()
    denied = []
    def observe(response):
        if response.status in (401, 403, 429):
            denied.append(True)
        if getattr(getattr(response, 'request', None), 'resource_type', None) == 'document':
            destination = urlsplit(response.url)
            expected = urlsplit(adapter().BOOK_MANAGE_URL)
            if (destination.scheme, destination.netloc, destination.path) != (expected.scheme, expected.netloc, expected.path):
                denied.append(True)
    try:
        check_page.on('response', observe)
        books = await read_books(check_page)
        current = urlsplit(check_page.url)
        expected = urlsplit(adapter().BOOK_MANAGE_URL)
        if denied or (current.scheme, current.netloc) != (target.scheme, target.netloc):
            return False
        if (current.scheme, current.netloc, current.path) != (expected.scheme, expected.netloc, expected.path):
            return False
        if await check_page.evaluate(ACCESS_CHALLENGE_JS) is not False:
            return False
        return any(b.get('book_id') == book_id and b.get('book_name') == book_name for b in books)
    except Exception:
        return False
    finally:
        await check_page.close()


async def open_existing_editor_for_read(page, url, number, book_id=None, book_name=None):
    """Retry only navigation/loading once, before any fill or publish operation."""
    for attempt in range(1, 3):
        try:
            response = await page.goto(url, wait_until='domcontentloaded', timeout=30000)
            if response is not None and response.status in (401, 403, 429):
                raise ValueError(f'第 {number} 章编辑页登录或权限异常，未重试')
            await hydrate(page)
            if attempt > 1:
                logger.info('Chapter %s editor read loaded on attempt %s', number, attempt)
            return
        except PlaywrightTimeoutError as exc:
            # hydrate also dismisses optional guides; never retry their clicks.
            if not str(exc).startswith(('Page.goto:', 'Locator.wait_for:', 'Page.wait_for_function:')):
                raise ValueError(f'第 {number} 章编辑页操作超时，非导航加载阶段，未重试') from exc
            if attempt == 2:
                raise ValueError(f'第 {number} 章编辑页加载超时，已尝试 2 次；请核对页面，不会自动重发') from exc
            target, current = urlsplit(url), urlsplit(page.url)
            if (current.scheme, current.netloc, current.path) == (target.scheme, target.netloc, '/main/writer/login'):
                if await page.evaluate(ACCESS_CHALLENGE_JS) is not False:
                    raise ValueError(f'第 {number} 章需要安全验证或权限处理，未重试') from exc
                if not await verify_same_session_target_access(page, target, book_id, book_name):
                    raise ValueError(f'第 {number} 章同会话目标作品访问核验失败，未重试') from exc
                logger.warning('Chapter %s attempt %s: same-session target access verified; retrying navigation once', number, attempt)
                continue
            if (current.scheme, current.netloc, current.path) != (target.scheme, target.netloc, target.path):
                raise ValueError(f'第 {number} 章编辑页跳转异常，请核对登录或访问权限，未重试') from exc
            blocked = await page.evaluate('''() => {
                const visible = e => !!(e.getBoundingClientRect().width && e.getBoundingClientRect().height);
                const challenge = [...document.querySelectorAll(
                    '[class*="captcha"],iframe[src*="captcha"],input[placeholder*="验证码"]')].some(visible);
                const nodes = [...document.querySelectorAll('[role="dialog"],.arco-modal')].filter(visible);
                if (!document.querySelector('.ProseMirror[spellcheck="false"]')) nodes.push(document.body);
                const text = nodes.filter(Boolean).map(e => e.innerText || '').join(' ');
                return challenge || /请先登录|重新登录|扫码登录|登录.*失效|安全验证|滑块验证|验证码|无权访问|没有权限|权限不足|暂无权限|访问受限|操作过于频繁/.test(text);
            }''')
            if blocked is not False:
                raise ValueError(f'第 {number} 章需要登录、安全验证或权限处理，未重试') from exc
            logger.warning('Chapter %s editor read load timed out on attempt %s; retrying navigation once', number, attempt)


async def snapshot(page, book_id, book_name, *, include_drafts=True):
    books = await read_books(page)
    if not any(b['book_id'] == book_id and b['book_name'] == book_name for b in books):
        raise ValueError('目标书名或账号作品不匹配')
    rows, _, _ = await adapter().fetch_chapter_items(page, book_id)
    drafts = []
    if include_drafts:
        drafts, total = await adapter().fetch_draft_list(page, book_id)
        if total != len(drafts):
            raise ValueError('草稿列表不完整，未执行提交')
    links = await page.locator('a[href]').evaluate_all("els=>els.map(e=>e.href).filter(u=>u.includes('/publish'))")
    return rows, drafts, links


async def prepare_release(db, workbench, project, request):
    if workbench.state.get('release'):
        raise ValueError('已有精修发布计划，请继续或核对现有计划')
    if (await db.execute(select(FanqieQueueItem.id).where(FanqieQueueItem.project_id == project.id))).first():
        raise ValueError('已有创作队列，请在完整精修稿项目建立发布计划')
    config = workbench.state['config']
    chapters = (await db.execute(select(Chapter).where(Chapter.project_id == project.id).order_by(Chapter.chapter_number))).scalars().all()
    count = config['chapter_count']
    if len(chapters) != count or [c.chapter_number for c in chapters] != list(range(1, count+1)):
        raise ValueError('需要全书连续、完整的本地正文')
    local = [{'number': c.chapter_number, 'title': c.title, 'content': render_content(c.content or '')} for c in chapters]
    if any(len(c['content']) < 100 for c in local) or len({c['title'] for c in local}) != count:
        raise ValueError('章节内容为空、过短或标题重复')
    if request.replace_count >= count:
        raise ValueError('替换章数必须小于全书章数')
    plan = build_schedule(local[request.replace_count:], request.first_day, now=datetime.now(BEIJING))
    connection = await db.get(FanqieConnection, project.user_id)
    if not connection or not config['book_id']:
        raise ValueError('请先登录番茄并绑定目标作品')
    imported = {r.number: r for r in request.accepted_receipts}
    if len(imported) != len(request.accepted_receipts) or any(n > request.replace_count for n in imported):
        raise ValueError('已有回执只能对应被替换章节且不能重复')
    async with author_page(connection.encrypted_session) as page:
        rows, drafts, links = await snapshot(page, config['book_id'], config['book_name'])
        if len(rows) != request.replace_count or sorted(int(r['pos']) for r in rows) != list(range(1, request.replace_count+1)):
            raise ValueError('番茄现有章节与替换范围不符，请核对作品')
        # A draft must be selected by its real ID; never pick an arbitrary slot.
        if len(drafts) > 1 or bool(drafts) != bool(request.draft_id):
            raise ValueError('请提供要复用的唯一现有草稿 ID；多份草稿需先整理')
        draft = next((d for d in drafts if str(d['item_id']) == request.draft_id), None)
        if request.draft_id and draft is None:
            raise ValueError('所选草稿不在这本书中')
        entries = []
        schedule = {r['number']: r for r in plan['chapters']}
        for c, chapter in zip(local, chapters):
            n = c['number']
            entry = {'number': n, 'title': c['title'], 'content_sha256': body_hash(c['content']),
                     'state': 'ready', 'remote_id': '', 'kind': 'new_scheduled', 'prepared_at': now()}
            if n in schedule:
                entry.update({k: schedule[n][k] for k in ('scheduled_at', 'timer_time')})
            remote = next((r for r in rows if int(r['pos']) == n), None)
            mode = 'modifychapter'
            if remote:
                entry.update(kind='replace_published', remote_id=str(remote['item_id']))
            elif draft and n == request.replace_count+1:
                remote = draft
                mode = 'modifydraft'
                entry.update(kind='replace_draft', remote_id=str(draft['item_id']))
            if n in imported:
                previous = imported[n]
                if previous.remote_id != entry['remote_id'] or previous.content_sha256 != entry['content_sha256']:
                    raise ValueError('已有提交回执与正文或远端 ID 不符')
                entry.update(state='accepted_pending_readback', response={'code': 0, 'remote_id': previous.remote_id},
                             submitted_at=previous.submitted_at, imported_receipt=True,
                             remote_status=receipt(remote)['remote_status'])
            elif remote:
                if remote.get('cant_modify_reason'):
                    raise ValueError(f"第 {n} 章暂不可修改：{remote['cant_modify_reason']}")
                rid = entry['remote_id']
                url = next((u for u in links if f'/publish/{rid}/' in u and f'/writer/{config['book_id']}/' in u), None)
                if not url:
                    raise ValueError(f'第 {n} 章没有可用的编辑入口')
                await open_existing_editor_for_read(page, url, n, config['book_id'], config['book_name'])
                before = await read_editor(page)
                entry.update(edit_url=url, before=before, before_sha256=body_hash(before['content']))
            entries.append(entry)
            db.add(FanqieQueueItem(project_id=project.id, chapter_id=chapter.id, chapter_number=n,
                                  title=c['title'], plan=chapter.summary or '', content=c['content'],
                                  content_hash=entry['content_sha256'], status='submitted' if n in imported else 'ready',
                                  remote_id=entry['remote_id'], remote_status=entry.get('remote_status', '')))
    workbench.state = {**workbench.state, 'release': {**plan, 'chapters': entries,
        'book_id': config['book_id'], 'book_name': config['book_name'], 'created_at': now(),
        'replace_count': request.replace_count, 'prepared_only': True}}
    workbench.mode = 'release'
    workbench.revision += 1
    await db.commit()


async def update_entry(factory, project_id, n, changes, *, pause_error=None):
    from app.services.fanqie_workbench import project_lock
    async with project_lock(project_id):
        async with factory() as db:
            wb = await db.get(FanqieWorkbench, project_id)
            state = deepcopy(wb.state)
            entry = state['release']['chapters'][n-1]
            entry.update(changes)
            wb.state = state
            wb.revision += 1
            item = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id == project_id, FanqieQueueItem.chapter_number == n))).scalar_one()
            item.remote_id = entry.get('remote_id', '')
            item.remote_status = entry.get('remote_status', '')
            item.status = {'ready': 'ready', 'preparing': 'submitting', 'submission_started': 'submitting',
                           'accepted_pending_readback': 'submitted', 'verified': 'submitted',
                           'uncertain': 'uncertain', 'rejected': 'uncertain'}.get(entry['state'], 'uncertain')
            item.error = entry.get('error', '')
            if pause_error:
                wb.run_status, wb.error = 'paused', pause_error
            await db.commit()
            return entry


async def refresh_manuscript(db, wb, project, chapter_numbers=None):
    """Prepare a new manuscript revision without losing IDs, dates or receipts."""
    if wb.run_status != 'paused' or not wb.state.get('release'):
        raise ValueError('请先暂停现有发布计划，再同步修改后的正文')
    plan = deepcopy(wb.state['release'])
    entries = plan['chapters']
    if any(e['state'] not in ('ready', 'verified', 'accepted_pending_readback') for e in entries):
        raise ValueError('存在进行中或结果不明确的提交，不能更新正文')
    chapters = (await db.execute(select(Chapter).where(Chapter.project_id == project.id).order_by(Chapter.chapter_number))).scalars().all()
    items = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id == project.id).order_by(FanqieQueueItem.chapter_number))).scalars().all()
    expected = list(range(1, len(entries)+1))
    if ([c.chapter_number for c in chapters] != expected or [i.chapter_number for i in items] != expected
            or [e['number'] for e in entries] != expected):
        raise ValueError('本地正文或发布队列不完整')
    selected = set(expected if chapter_numbers is None else chapter_numbers)
    if not selected or not selected.issubset(expected):
        raise ValueError('指定章节编号不存在于发布计划')
    changes = []
    daily, monthly = {}, {}
    for chapter, item, entry in zip(chapters, items, entries):
        if item.content_hash != entry['content_sha256'] or body_hash(item.content) != entry['content_sha256']:
            raise ValueError('原发布快照校验失败')
        content = render_content(chapter.content or '')
        if chapter.title != entry['title'] or item.title != entry['title'] or len(content) < 100:
            raise ValueError('此操作仅支持保留标题的正文修订，且正文不能为空')
        # Unprepared chapters retain their immutable published/queued body.
        count = len(re.sub(r'\s', '', content if chapter.chapter_number in selected else item.content))
        if entry.get('scheduled_at'):
            day, month = entry['scheduled_at'][:10], entry['scheduled_at'][:7]
            daily[day] = daily.get(day, 0) + count
            monthly[month] = monthly.get(month, 0) + count
        if chapter.chapter_number in selected and body_hash(content) != entry['content_sha256']:
            if entry['state'] == 'ready' and (entry.get('submitted_at') or entry.get('response')):
                raise ValueError('未核对的提交回执不能被替换')
            if (entry.get('scheduled_at') and datetime.fromisoformat(entry['scheduled_at']) <= datetime.now(BEIJING)
                    and entry['state'] not in ('verified', 'accepted_pending_readback')):
                raise ValueError('待修订章节的排期已过期，请先核对')
            changes.append((chapter, item, entry, content))
    if any(v >= 10000 for v in daily.values()) or any(v >= 250000 for v in monthly.values()):
        raise ValueError('修订后的正文超过当前排期字数上限')
    accepted = [c for c in changes if c[2]['state'] in ('verified', 'accepted_pending_readback')]
    remote_before = {}
    if accepted:
        connection = await db.get(FanqieConnection, project.user_id)
        if not connection:
            raise ValueError('请先连接番茄账号')
        async with author_page(connection.encrypted_session) as page:
            rows, _, links = await snapshot(page, plan['book_id'], plan['book_name'], include_drafts=False)
            for chapter, item, entry, content in accepted:
                rid, n = entry['remote_id'], entry['number']
                row = next((r for r in rows if str(r['item_id']) == rid), None)
                if not row or int(row['pos']) != n or clean_title(row['title']) != item.title:
                    raise ValueError(f'第 {n} 章远端身份不匹配，未更新发布计划')
                if row.get('cant_modify_reason'):
                    raise ValueError(f"第 {n} 章暂不可修订：{row['cant_modify_reason']}")
                schedule_receipt = replacement_schedule_receipt(row, entry) if entry.get('scheduled_at') else {}
                if entry.get('volume_name'):
                    verify_chapter_volume(row, entry)
                    await adapter().fetch_chapter_items(page, plan['book_id'])
                    await select_management_volume(page, entry['volume_name'])
                    links = await page.locator('a[href]').evaluate_all('els=>els.map(e=>e.href)')
                url = next((u for u in links if f"/writer/{plan['book_id']}/publish/{rid}/" in u), None)
                if not url:
                    raise ValueError(f'第 {n} 章没有编辑入口')
                await open_existing_editor_for_read(page, url, n, plan['book_id'], plan['book_name'])
                before = await read_editor(page)
                if before['title'] != item.title or body_hash(before['content']) != entry['content_sha256']:
                    raise ValueError(f'第 {n} 章远端正文存在计划以外的变化，未覆盖')
                remote_before[n] = (url, before, schedule_receipt)
    # All remote reads must succeed before updating any immutable snapshot.
    for chapter, item, entry, content in changes:
        previous = {k: deepcopy(v) for k, v in entry.items() if k != 'history'}
        previous['content'] = item.content
        previous['characters_including_punctuation'] = len(re.sub(r'\s', '', item.content))
        previous['archived_at'] = now()
        history = [*entry.get('history', []), previous]
        if entry['number'] in remote_before:
            url, before, schedule_receipt = remote_before[entry['number']]
            identity = {k: entry[k] for k in ('number', 'title', 'remote_id', 'scheduled_at', 'timer_time', 'volume_id', 'volume_name') if k in entry}
            entry.clear()
            entry.update(identity, kind='replace_scheduled' if identity.get('scheduled_at') and not schedule_receipt.get('schedule_executed') else 'replace_published',
                         edit_url=url, before=before, before_sha256=body_hash(before['content']))
            entry.update(schedule_receipt)
        entry.update(content_sha256=body_hash(content), history=history, state='ready', error='',
                     characters_including_punctuation=len(re.sub(r'\s', '', content)), prepared_at=now())
        item.content, item.content_hash = content, entry['content_sha256']
        item.status, item.error, item.remote_status = 'ready', '', ''
    if changes:
        plan.update(daily_characters=dict(sorted(daily.items())), monthly_characters=dict(sorted(monthly.items())),
                    manuscript_refreshed_at=now(), prepared_only=True)
        wb.state = {**wb.state, 'release': plan}
        wb.error = ''
        wb.revision += 1
        await db.commit()
    return {'revision': wb.revision, 'updated_chapters': [c[0].chapter_number for c in changes],
            'replacements': [c[0].chapter_number for c in accepted]}


def replacement_schedule_receipt(row, entry):
    """Only live publication evidence can turn an elapsed timer into a revision."""
    result = verified_schedule_receipt(row, entry, entry['remote_id'])
    elapsed = datetime.fromisoformat(entry['scheduled_at']) <= datetime.now(BEIJING)
    if (elapsed or entry['kind'] == 'replace_published') and not result.get('schedule_executed'):
        raise ValueError('历史排期缺少已执行的发布证据，未修订')
    return result


def prepared_executed_revision(entry):
    """Admission to the worker only; it must still recheck the live platform.

    An elapsed date or cached execution boolean alone is never sufficient.
    Require the prepared old-body snapshot and matching archived receipt that
    refresh_manuscript retained after its successful remote readback.
    """
    try:
        if (entry['state'] != 'ready' or entry['kind'] != 'replace_published'
                or entry.get('response') or entry.get('submitted_at')
                or not str(entry['remote_id']).isdigit()
                or entry.get('display_status') != 1
                or any(entry.get(key) is not True for key in
                       ('schedule_verified', 'schedule_executed', 'publication_verified'))):
            return False
        scheduled = datetime.fromisoformat(entry['scheduled_at'])
        published = datetime.fromisoformat(entry['published_at'])
        if (scheduled.tzinfo is None or published.tzinfo is None
                or scheduled != published or int(scheduled.timestamp()) != entry['timer_time']
                or published > datetime.now(BEIJING)):
            return False
        previous = entry['history'][-1]
        if (previous['state'] not in ('verified', 'accepted_pending_readback')
                or previous.get('schedule_verified') is not True
                or previous.get('response', {}).get('code') != 0
                or str(previous['response'].get('remote_id')) != entry['remote_id']
                or any(previous[key] != entry[key] for key in
                       ('number', 'title', 'remote_id', 'scheduled_at', 'timer_time'))):
            return False
        before = entry['before']
        return (before['title'] == entry['title'] and bool(before['content'])
                and body_hash(before['content']) == entry['before_sha256']
                == previous['content_sha256'] == body_hash(previous['content']))
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return False


async def recheck_executed_schedule(page, release, entry):
    # Fetching chapter items navigates the page. Use another page in the same
    # authenticated context so the filled editor and its settings stay intact.
    check_page = await page.context.new_page()
    try:
        rows, _, _ = await snapshot(check_page, release['book_id'], release['book_name'], include_drafts=False)
        row = next((r for r in rows if str(r['item_id']) == entry['remote_id']), None)
        if not row or row.get('cant_modify_reason'):
            raise ValueError('提交前已发布章节状态改变，未提交')
        verify_chapter_volume(row, entry)
        result = replacement_schedule_receipt(row, entry)
        if not result.get('schedule_executed'):
            raise ValueError('提交前未能确认原定时已经执行，未提交')
        return result
    finally:
        await check_page.close()


async def verify_entry(page, book_id, entry, item, book_name=None):
    rows, _, _ = await adapter().fetch_chapter_items(page, book_id)
    row = next((r for r in rows if str(r['item_id']) == entry['remote_id']), None)
    if not row or int(row['pos']) != item.chapter_number:
        raise ValueError('已提交章节尚未在正确位置回读，保持回执并停止重发')
    verify_chapter_volume(row, entry)
    result = {'remote_status': receipt(row)['remote_status'], 'checked_at': now()}
    if entry.get('volume_id'):
        result['volume_verified'] = True
    if clean_title(row['title']) != item.title:
        if entry['kind'] == 'replace_published':
            return {**result, 'remote_status': '修改已接收，待审核新正文', 'state': 'accepted_pending_readback'}
        raise ValueError('远端章节标题与提交不符')
    if entry.get('scheduled_at'):
        response = entry.get('response') or {}
        if (entry['kind'] == 'replace_published'
                and type(response.get('code')) is int and response['code'] == 0
                and response.get('remote_id') == entry['remote_id']
                and all(entry.get(k) is True for k in ('schedule_executed', 'publication_verified', 'schedule_verified'))
                and entry.get('number') == item.chapter_number and entry.get('title') == item.title
                and row.get('timer_time') in ('', None) and row.get('display_status') != 1):
            # This is only a pending receipt, never fresh proof of publication.
            published, planned = str(row.get('create_time', '')), str(entry.get('timer_time', ''))
            if (not published.isdigit() or not planned.isdigit() or int(published) != int(planned)
                    or int(planned) > int(datetime.now(BEIJING).timestamp())):
                raise ValueError('Platform publication time differs from the approved plan')
            return {**result, 'state': 'accepted_pending_readback', 'body_verified': False,
                    'schedule_readback_pending': True,
                    'remote_status': '修改已接收，当前平台状态尚不能确认原定时发布的最终回读'}
        result.update(verified_schedule_receipt(row, entry, entry['remote_id']))
        if entry.get('schedule_readback_pending'):
            result['schedule_readback_pending'] = False
    if row.get('cant_modify_reason'):
        return {**result, 'state': 'accepted_pending_readback'}
    if entry.get('volume_name'):
        await select_management_volume(page, entry['volume_name'])
    # Only follow an edit link actually offered by the live chapter management UI.
    rid = entry['remote_id']
    links = await page.locator('a[href]').evaluate_all('els=>els.map(e=>e.href)')
    url = next((u for u in links if f'/writer/{book_id}/publish/{rid}/' in u), None)
    if not url:
        return {**result, 'state': 'accepted_pending_readback'}
    await open_existing_editor_for_read(page, url, entry.get('number', item.chapter_number), book_id, book_name)
    value = await read_editor(page)
    if value['title'] != item.title or body_hash(value['content']) != entry['content_sha256']:
        if (entry['kind'] in ('replace_published', 'replace_scheduled')
                and entry.get('response', {}).get('code') == 0
                and value['title'] == entry.get('before', {}).get('title')
                and body_hash(value['content']) == entry.get('before_sha256')):
            return {**result, 'state': 'accepted_pending_readback', 'body_verified': False,
                    'remote_status': '修改已接收，待审核新正文'}
        raise ValueError('远端正文与精修稿不一致，请核对；不会自动重发')
    return {**result, 'state': 'verified', 'body_verified': True, 'verified_at': now()}


async def check_ai(page):
    value = await page.evaluate('''() => {
        for (const label of document.querySelectorAll('label')) {
            if (label.textContent.trim() !== '是' || !label.querySelector('input[type=radio]')?.checked) continue;
            let p=label;
            for(let n=0; p&&n<6; n++,p=p.parentElement) if(p.textContent.includes('是否使用AI')) return true;
        }
        return false;
    }''')
    if not value:
        raise ValueError('未确认使用 AI 创作声明，停止提交')


async def process_release_next(project_id, factory):
    from app.services.fanqie_workbench import project_lock
    async with project_lock(project_id):
        async with factory() as db:
            wb = await db.get(FanqieWorkbench, project_id)
            if wb.run_status != 'running':
                return
            release = wb.state['release']
            scope = release.get('active_chapter_numbers')
            entries = release['chapters']
            if scope is not None:
                entries = [e for e in entries if e['number'] in scope]
                if (not scope or len(entries) != len(scope)
                        or any(e['kind'] not in ('replace_published', 'replace_scheduled') for e in entries)):
                    wb.run_status, wb.error = 'paused', '指定提交范围不完整或包含非既有章节'
                    await db.commit()
                    return
            entry = next((e for e in entries if e['state'] not in ('verified', 'accepted_pending_readback')), None)
            if not entry:
                unfinished = any(e['state'] not in ('verified', 'accepted_pending_readback') for e in release['chapters'])
                wb.run_status = 'paused' if scope is not None and unfinished else 'completed'
                if scope is not None:
                    wb.state = {**wb.state, 'release': {**release, 'active_chapter_numbers': None,
                        'last_submission_scope': {'chapter_numbers': scope, 'state': 'submissions_finished', 'finished_at': now()}}}
                    wb.revision += 1
                wb.error = ''
                await db.commit()
                return
            if entry['state'] != 'ready':
                wb.run_status, wb.error = 'paused', '存在未核对的提交，已停止自动重试'
                await db.commit()
                return
            n = entry['number']
            item = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id == project_id, FanqieQueueItem.chapter_number == n))).scalar_one()
            if body_hash(item.content) != entry['content_sha256']:
                wb.run_status, wb.error = 'paused', '发布快照发生变化，已停止'
                await db.commit()
                return
            project = await db.get(Project, project_id)
            conn = await db.get(FanqieConnection, project.user_id)
            encrypted_session = conn.encrypted_session
            interval = wb.state['config']['interval_seconds']
    phase = 'preparing'
    try:
        entry = await update_entry(factory, project_id, n, {'state': phase, 'error': ''})
        async with author_page(encrypted_session) as page:
            rows, drafts, links = await snapshot(page, release['book_id'], release['book_name'],
                                                include_drafts=entry['kind'] in ('new_scheduled', 'replace_draft'))
            execution_receipt = {}
            if entry.get('volume_name') and not entry.get('volume_id'):
                remote=await ensure_native_volume(page,release['book_id'],release['volumes'],n)
                async with project_lock(project_id):
                    async with factory() as db:
                        wb=await db.get(FanqieWorkbench,project_id)
                        state=deepcopy(wb.state)
                        apply_volume_mapping(state['release'],release['volumes'],remote,now())
                        wb.state=state;wb.revision+=1
                        await db.commit()
                        entry=deepcopy(state['release']['chapters'][n-1])
            if entry['kind'] == 'new_scheduled':
                if len(rows) != n-1 or any(int(r['pos']) == n for r in rows) or drafts:
                    raise ValueError('远端序号或草稿状态已变化，未创建新章节')
                url = next((u for u in links if f"/writer/{release['book_id']}/publish/?" in u), None)
                if not url:
                    raise ValueError('未找到平台的新建章节入口')
                await page.goto(url, wait_until='domcontentloaded')
                await finish_editor_guide(page)
                await adapter().wait_for_editor_ready(page, draft_action='继续编辑')
                if entry.get('volume_name'):
                    await select_editor_volume(page, entry['volume_name'])
                await fill_verified_editor(page, n, item.title, item.content)
            else:
                collection = rows if entry['kind'] in ('replace_published', 'replace_scheduled') else drafts
                remote = next((r for r in collection if str(r['item_id']) == entry['remote_id']), None)
                if not remote or remote.get('cant_modify_reason'):
                    raise ValueError('目标章节暂不可编辑，未覆盖')
                if entry['kind'] != 'replace_draft':
                    if (int(remote.get('pos', 0)) != n
                            or clean_title(remote.get('title', '')) != entry['before']['title']):
                        raise ValueError('目标章节身份或序号改变，未覆盖')
                    if entry.get('scheduled_at'):
                        execution_receipt = replacement_schedule_receipt(remote, entry)
                        if execution_receipt.get('schedule_executed'):
                            entry = await update_entry(factory, project_id, n,
                                {**execution_receipt, 'kind': 'replace_published'})
                    verify_chapter_volume(remote, entry)
                    if entry.get('volume_name'):
                        await adapter().fetch_chapter_items(page, release['book_id'])
                        await select_management_volume(page, entry['volume_name'])
                        links = await page.locator('a[href]').evaluate_all('els=>els.map(e=>e.href)')
                url = next((u for u in links if f"/publish/{entry['remote_id']}/" in u), None)
                if not url:
                    raise ValueError('平台未提供目标章节编辑入口')
                if entry['before']['content']:
                    await open_existing_editor_for_read(page, url, n, release['book_id'], release['book_name'])
                else:
                    await page.goto(url, wait_until='domcontentloaded')
                    await finish_editor_guide(page)
                    await adapter().wait_for_editor_ready(page, draft_action='继续编辑')
                if entry['kind']=='replace_draft' and entry.get('volume_name'):
                    await select_editor_volume(page, entry['volume_name'])
                await adapter().dismiss_overlays(page, draft_action='继续编辑')
                await adapter().dismiss_edit_hint(page)
                current = await read_editor(page)
                if (body_hash(current['content']), current['title']) not in {
                    (entry['before_sha256'], entry['before']['title']), (entry['content_sha256'], item.title),
                    (entry['content_sha256'], entry['before']['title'])}:
                    raise ValueError('目标正文存在计划以外的修改，未覆盖')
                if body_hash(current['content']) != entry['content_sha256'] or current['title'] != item.title:
                    await fill_verified_editor(page, n, item.title, item.content, previous=current)
            await adapter()._navigate_to_publish_settings(page, use_ai=True, draft_action='继续编辑')
            await check_ai(page)
            if entry.get('scheduled_at') and not execution_receipt.get('schedule_executed'):
                await configure_native_schedule(page, datetime.fromisoformat(entry['scheduled_at']))
            current = await read_editor(page)
            if current['title'] != item.title or body_hash(current['content']) != entry['content_sha256']:
                raise ValueError('提交前正文校验不符，未提交')
            await adapter()._check_daily_limit(page)
            button = page.get_by_role('button', name=re.compile(r'^(确认提交|确认发布)$'))
            if await button.count() != 1 or not await button.is_visible():
                raise ValueError('无法唯一确定提交按钮')
            if execution_receipt.get('schedule_executed'):
                checked = await recheck_executed_schedule(page, release, entry)
                entry = await update_entry(factory, project_id, n,
                    {**checked, 'execution_checked_before_submission_at': now()})
            phase = 'submission_started'
            entry = await update_entry(factory, project_id, n, {'state': phase, 'submitted_at': now(), 'body_verified_at_submission': True})
            async with page.expect_response(lambda r: '/api/author/publish_article/' in r.url and r.request.method == 'POST', timeout=45000) as pending:
                await button.click(no_wait_after=True)
            response = await pending.value
            result = await response.json()
            rid = str((result.get('data') or {}).get('item_id') or '')
            safe_result = {'code': result.get('code'), 'remote_id': rid}
            message = result.get('msg') or result.get('message')
            if isinstance(message, str):
                message = re.sub(r'https?://\S+|\bsk-[\w-]+|(?i:bearer)\s+\S+', '[redacted]', message)
                safe_result['message'] = re.sub(r'\s+', ' ', message).strip()[:300]
            if type(result.get('code')) is not int:
                raise ValueError('提交结果缺少明确状态码，需要核对，不能按拒绝自动恢复')
            if result.get('code') != 0:
                phase = 'rejected'
                await update_entry(factory, project_id, n, {'state': phase, 'response': safe_result})
                raise ValueError(f"番茄拒绝本次提交（{result.get('code')}）：{safe_result.get('message') or '请检查平台提示'}")
            if not rid.isdigit():
                raise ValueError('已接收但缺少章节 ID，需要核对')
            old_id = entry['remote_id']
            phase = 'accepted_pending_readback'
            entry = await update_entry(factory, project_id, n, {'state': phase, 'remote_id': rid, 'response': safe_result})
            if old_id and old_id != rid:
                raise ValueError('替换返回了不同章节 ID，需要核对')
            result = await verify_entry(page, release['book_id'], entry, item, release['book_name'])
            await update_entry(factory, project_id, n, result)
        await asyncio.sleep(interval)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        detail = str(exc)[:300] if isinstance(exc, (ValueError, PublisherError)) else f'{type(exc).__name__}：发布步骤未完成，请核对连接及平台状态'
        state = phase if phase in ('accepted_pending_readback', 'rejected') else 'uncertain' if phase == 'submission_started' else 'ready'
        await update_entry(factory, project_id, n, {'state': state, 'error': detail}, pause_error=detail)


async def reconcile_release(project_id, factory, *, start_chapter=1):
    async with factory() as db:
        wb = await db.get(FanqieWorkbench, project_id)
        release = deepcopy(wb.state['release'])
        project = await db.get(Project, project_id)
        conn = await db.get(FanqieConnection, project.user_id)
        items = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id == project_id))).scalars().all()
    if (type(start_chapter) is not int or start_chapter < 1
            or start_chapter not in {e['number'] for e in release['chapters']}):
        raise ValueError('回读起始章节超出发布计划')
    entries = [e for e in release['chapters'] if e['number'] >= start_chapter
               and e['state'] in ('accepted_pending_readback', 'verified')]
    by_number = {i.chapter_number: i for i in items}
    async with author_page(conn.encrypted_session) as page:
        await snapshot(page, release['book_id'], release['book_name'], include_drafts=False)
        for entry in entries:
            result = await verify_entry(page, release['book_id'], entry, by_number[entry['number']], release['book_name'])
            await update_entry(factory, project_id, entry['number'], {**result, 'error': ''})
    return {'checked': len(entries), 'start_chapter': start_chapter}


async def recover_rejected_submission(db, wb, project, number):
    """Explicitly prepare one proven rejected replacement; never publish here."""
    if wb.run_status != 'paused' or not wb.state.get('release'):
        raise ValueError('请先暂停现有发布计划')
    plan = deepcopy(wb.state['release'])
    if not 1 <= number <= len(plan['chapters']):
        raise ValueError('章节号超出发布计划')
    entry = plan['chapters'][number-1]
    response = entry.get('response') or {}
    code = response.get('code')
    if (entry.get('number') != number or entry['state'] != 'rejected'
            or type(code) is not int or code == 0 or not entry.get('submitted_at')
            or entry.get('kind') not in ('replace_published', 'replace_scheduled')
            or not str(entry.get('remote_id') or '').isdigit()):
        raise ValueError('仅支持有明确拒绝回执的既有章节替换，未知结果不能恢复')
    if response.get('remote_id') and str(response['remote_id']) != entry['remote_id']:
        raise ValueError('拒绝回执章节身份不符')
    item = (await db.execute(select(FanqieQueueItem).where(
        FanqieQueueItem.project_id == project.id, FanqieQueueItem.chapter_number == number))).scalar_one()
    before = entry.get('before') or {}
    if (item.remote_id != entry['remote_id'] or item.title != entry['title']
            or item.content_hash != entry['content_sha256'] or body_hash(item.content) != entry['content_sha256']
            or before.get('title') != item.title or not before.get('content')
            or body_hash(before['content']) != entry.get('before_sha256')
            or entry['before_sha256'] == entry['content_sha256']):
        raise ValueError('原正文或待发布快照校验失败，不能恢复')
    conn = await db.get(FanqieConnection, project.user_id)
    if not conn:
        raise ValueError('请先连接番茄账号')
    async with author_page(conn.encrypted_session) as page:
        rows, _, links = await snapshot(page, plan['book_id'], plan['book_name'], include_drafts=False)
        row = next((r for r in rows if str(r['item_id']) == entry['remote_id']), None)
        if (not row or int(row.get('pos', 0)) != number or clean_title(row.get('title', '')) != item.title
                or row.get('cant_modify_reason')):
            raise ValueError('远端章节身份改变或暂不可编辑，不能恢复')
        schedule = replacement_schedule_receipt(row, entry) if entry.get('scheduled_at') else {}
        verify_chapter_volume(row, entry)
        if entry.get('volume_name'):
            await select_management_volume(page, entry['volume_name'])
            links = await page.locator('a[href]').evaluate_all('els=>els.map(e=>e.href)')
        url = next((u for u in links if f"/writer/{plan['book_id']}/publish/{entry['remote_id']}/" in u), None)
        if not url:
            raise ValueError('平台未提供目标章节编辑入口')
        await open_existing_editor_for_read(page, url, number, plan['book_id'], plan['book_name'])
        current = await read_editor(page)
        if current['title'] != item.title or body_hash(current['content']) != entry['before_sha256']:
            raise ValueError('远端并非完整原正文，可能已接收或发生漂移，不能恢复')
    attempt = {k: deepcopy(entry[k]) for k in ('response', 'submitted_at', 'error', 'body_verified_at_submission') if k in entry}
    attempt.update(state='rejected', recovery_checked_at=now())
    entry['attempts'] = [*entry.get('attempts', []), attempt]
    for key in ('response', 'submitted_at', 'body_verified_at_submission'):
        entry.pop(key, None)
    entry.update(schedule, state='ready', error='', edit_url=url, rejected_recovery_at=now())
    item.status, item.error, item.remote_status = 'ready', '', ''
    wb.state = {**wb.state, 'release': plan}
    wb.error = ''
    wb.revision += 1
    await db.commit()
    return {'revision': wb.revision, 'number': number, 'state': 'ready', 'run_status': wb.run_status}


async def recover_empty_draft(db, wb, project, number, draft_id):
    """Bind an explicitly selected autosaved draft after a pre-submit failure."""
    release = deepcopy(wb.state['release'])
    if not 1 <= number <= len(release['chapters']):
        raise ValueError('章节号超出发布计划')
    entry = release['chapters'][number-1]
    if entry['state'] != 'ready' or entry.get('response') or entry.get('submitted_at'):
        raise ValueError('已尝试提交的章节不能通过草稿恢复重新发布')
    item = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id == project.id, FanqieQueueItem.chapter_number == number))).scalar_one()
    conn = await db.get(FanqieConnection, project.user_id)
    async with author_page(conn.encrypted_session) as page:
        rows, drafts, links = await snapshot(page, release['book_id'], release['book_name'])
        if any(int(r['pos']) == number for r in rows):
            raise ValueError('该章位置已有远端正文，不能恢复成新提交')
        if len(drafts) != 1 or str(drafts[0]['item_id']) != draft_id:
            raise ValueError('目标并非唯一的已知草稿')
        url = next((u for u in links if f'/publish/{draft_id}/' in u), None)
        if not url:
            raise ValueError('平台未提供草稿编辑入口')
        await page.goto(url, wait_until='domcontentloaded')
        await adapter().wait_for_editor_ready(page, draft_action='继续编辑')
        current = await read_editor(page)
        if current['title'].strip() or normalize_editor_text(current['content']):
            if current['title'] != item.title or body_hash(current['content']) != entry['content_sha256']:
                raise ValueError('草稿包含不匹配的内容，未覆盖或删除')
        entry.update(kind='replace_draft', remote_id=draft_id, before=current,
                     before_sha256=body_hash(current['content']), edit_url=url, error='', recovered_at=now())
    wb.state = {**wb.state, 'release': release}
    wb.error = ''
    wb.revision += 1
    item.remote_id, item.error = draft_id, ''
    await db.commit()
