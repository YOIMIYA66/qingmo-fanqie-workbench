"""Move existing native timers without opening or resubmitting chapter bodies."""
import asyncio
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, time, timedelta
import re
from urllib.parse import urlsplit

from sqlalchemy import select
from app.models.fanqie import FanqieConnection, FanqieQueueItem
from app.services.fanqie_publisher import adapter, author_page, read_books, PublisherError
from app.services.fanqie_schedule import BEIJING, verified_schedule_receipt
from app.services.fanqie_volumes import select_management_volume, verify_chapter_volume, validate_remote_volumes
from app.services.fanqie_release import body_hash, clean_title, now


def build_flexible_schedule(chapters, first_day, *, current_time, occupied_months=None):
    """Preserve order; take up to three chapters when their platform count fits."""
    if current_time.tzinfo is None or not chapters:
        raise ValueError('需要当前时间与连续章节')
    numbers = [c['number'] for c in chapters]
    if numbers != list(range(numbers[0], numbers[0]+len(numbers))):
        raise ValueError('待排期章节必须连续且不重复')
    if any(type(c['words']) is not int or not 0 < c['words'] <= 10000 for c in chapters):
        raise ValueError('平台字数无效或单章超过一万字')
    monthly = defaultdict(int, occupied_months or {})
    days, entries, offset = [], [], 0
    while offset < len(chapters):
        stamp = datetime.combine(first_day+timedelta(days=len(days)), time(8), BEIJING)
        if stamp <= current_time:
            raise ValueError('改期必须从未来的北京时间08:00开始')
        group, words = [], 0
        for chapter in chapters[offset:offset+3]:
            if words+chapter['words'] > 10000:
                break
            group.append(chapter); words += chapter['words']
        monthly[stamp.strftime('%Y-%m')] += words
        if monthly[stamp.strftime('%Y-%m')] >= 250000:
            raise ValueError('目标月份达到当前工作台25万字上限')
        days.append({'date':stamp.date().isoformat(), 'numbers':[c['number'] for c in group], 'words':words})
        entries.extend({**c, 'scheduled_at':stamp.isoformat(), 'timer_time':int(stamp.timestamp())} for c in group)
        offset += len(group)
    return {'time':'08:00', 'timezone':'Asia/Shanghai', 'max_chapters_per_day':3,
            'daily_limit':10000, 'days':days, 'chapters':entries, 'monthly_words':dict(monthly)}


async def inventory(page, release):
    books = await read_books(page)
    if not any(b['book_id']==release['book_id'] and b['book_name']==release['book_name'] for b in books):
        raise ValueError('目标作品身份不匹配')
    tasks, words = [], {}

    async def capture(response):
        data = await response.json()
        if data.get('code') != 0:
            return
        for row in (data.get('data') or {}).get('item_list', []):
            rid, count = str(row['item_id']), row.get('word_number')
            if type(count) is not int or count <= 0:
                raise ValueError('平台没有返回有效正文字数')
            if rid in words and words[rid] != count:
                raise ValueError('读取过程中平台正文字数发生变化')
            words[rid] = count

    def observe(response):
        if urlsplit(response.url).hostname == 'fanqienovel.com' and '/api/author/chapter/chapter_list/' in response.url:
            tasks.append(asyncio.create_task(capture(response)))
    page.on('response', observe)
    try:
        rows, _, volumes = await adapter().fetch_chapter_items(page, release['book_id'])
        if tasks:
            await asyncio.gather(*tasks)
    finally:
        page.remove_listener('response', observe)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    if set(words) != {str(r['item_id']) for r in rows}:
        raise ValueError('平台字数列表不完整')
    for row in rows:
        row['word_number'] = words[str(row['item_id'])]
    return rows, volumes


def validate_inventory(rows, volumes, release, content_by_number):
    entries = release['chapters']
    if (len(rows) != len(entries) or len({str(r['item_id']) for r in rows}) != len(entries)
            or sorted(int(r['pos']) for r in rows) != list(range(1,len(entries)+1))):
        raise ValueError('线上目录不完整或章节顺序已改变')
    validate_remote_volumes(volumes, release['volumes'], rows)
    by_id = {str(r['item_id']):r for r in rows}
    for e in entries:
        row = by_id.get(e['remote_id'])
        if not row or int(row['pos']) != e['number'] or clean_title(row['title']) != e['title']:
            raise ValueError('章节身份或标题变化')
        verify_chapter_volume(row, e)
        text = content_by_number[e['number']]
        if body_hash(text) != e['content_sha256'] or len(re.sub(r'\s','',text)) != row['word_number']:
            raise ValueError(f"第{e['number']}章正文快照或平台字数变化，未改期")
        if e.get('scheduled_at'):
            verified_schedule_receipt(row, e, e['remote_id'])
    return by_id


async def inputs(db, wb, project):
    conn = await db.get(FanqieConnection, project.user_id)
    if not conn:
        raise ValueError('请先连接番茄')
    items = (await db.execute(select(FanqieQueueItem).where(FanqieQueueItem.project_id==project.id))).scalars().all()
    return conn, {i.chapter_number:i.content for i in items}


async def save_plan(db, wb, release):
    wb.state = {**wb.state, 'release':deepcopy(release)}
    wb.revision += 1
    await db.commit()


async def prepare(db, wb, project, first_day):
    release = deepcopy(wb.state.get('release') or {})
    if (not release.get('chapters') or any(e['state']!='verified' or not e.get('body_verified') for e in release['chapters'])):
        raise ValueError('请先完整核对已提交正文')
    previous = release.get('reschedule')
    if previous and previous['state'] != 'completed':
        raise ValueError('已有未完成改期，请继续或核对原计划')
    conn, content = await inputs(db, wb, project)
    async with author_page(conn.encrypted_session) as page:
        rows, volumes = await inventory(page, release)
    by_id = validate_inventory(rows, volumes, release, content)
    current = datetime.now(BEIJING)
    future, occupied = [], defaultdict(int)
    for e in release['chapters']:
        row = by_id[e['remote_id']]
        if row['display_status'] == 1:
            if row.get('timer_time') not in ('', None):
                raise ValueError('已公开章节仍有待执行时间，需核对')
            month = datetime.fromtimestamp(int(row['create_time']),BEIJING).strftime('%Y-%m')
            occupied[month] += row['word_number']
        elif (row['display_status']==10 and str(row.get('timer_time','')).isdigit()
              and int(row['timer_time']) > int(current.timestamp()) and not row.get('cant_modify_reason')):
            future.append({'number':e['number'],'title':e['title'],'words':row['word_number'],
                           'remote_id':e['remote_id'],'old_timer_time':int(row['timer_time']),
                           'old_scheduled_at':e['scheduled_at']})
        else:
            raise ValueError('存在审核中或状态不明的章节，未准备改期')
    if [c['number'] for c in future] != list(range(len(release['chapters'])-len(future)+1,len(release['chapters'])+1)):
        raise ValueError('仅支持保留已公开前缀并调整后续完整章节')
    plan = build_flexible_schedule(future, first_day, current_time=current, occupied_months=occupied)
    if any(c['timer_time'] > c['old_timer_time'] for c in plan['chapters']):
        raise ValueError('此入口只支持按序提前或保留现有排期')
    for c in plan['chapters']:
        c['state'] = 'verified' if c['timer_time']==c['old_timer_time'] else 'ready'
    if previous:
        release.setdefault('reschedule_history',[]).append(previous)
    plan.update(state='prepared', prepared_at=now(), count_method='live platform word_number verified against exact local non-whitespace text',
                preserved_published=[e['number'] for e in release['chapters'] if e['number'] not in {c['number'] for c in future}])
    release['reschedule']=plan
    await save_plan(db,wb,release)
    return {'revision':wb.revision,'days':plan['days'],'changes':sum(c['state']=='ready' for c in plan['chapters'])}


async def open_timer_dialog(page, entry, old_stamp):
    await select_management_volume(page, entry['volume_name'])
    # The native feature announcement can cover the first row's clock.
    tip = page.locator('.chapter-setting-wrap-tips:visible').filter(
        has=page.get_by_text('新增「读者纠错」功能', exact=True))
    if await tip.count() == 1:
        acknowledge = tip.get_by_role('button', name='我知道了', exact=True)
        if await acknowledge.count() != 1:
            raise ValueError('读者纠错功能提示的关闭按钮不唯一')
        await acknowledge.click()
        await tip.wait_for(state='hidden')
    row=page.locator('tr').filter(has=page.locator(f'a[href*="/publish/{entry["remote_id"]}/"]'))
    if await row.count()!=1:
        raise ValueError('不能唯一定位原章节改期入口')
    icon=row.locator('.chapter-table-timing .tomato-clock')
    if await icon.count()!=1:
        raise ValueError('目标章节没有唯一的修改定时入口')
    await icon.click()
    modal=page.locator('.arco-modal:visible').filter(has=page.locator('.arco-modal-title',has_text='修改定时'))
    await modal.wait_for(state='visible')
    expected_title=f"第{entry['number']}章 {entry['title']}"
    label=modal.locator('.publish-confirm-card').first.locator('.card-content-line-control')
    if await modal.count()!=1 or (await label.inner_text()).strip()!=expected_title:
        raise ValueError('改期对话框的章节身份不匹配')
    switch=modal.get_by_role('switch')
    if await switch.count()!=1 or await switch.get_attribute('aria-checked')!='true':
        raise ValueError('原生定时未启用，不改为即时发布')
    date_input=modal.get_by_placeholder('请选择日期',exact=True)
    time_input=modal.get_by_placeholder('请选择时间',exact=True)
    if (await date_input.input_value()!=old_stamp.strftime('%Y-%m-%d')
            or await time_input.input_value() not in (old_stamp.strftime('%H:%M'),old_stamp.strftime('%H:%M:%S'))):
        raise ValueError('改期对话框原时间与计划不符')
    return modal,date_input,time_input


async def next_change(db, wb, project):
    release=deepcopy(wb.state.get('release') or {})
    plan=release.get('reschedule')
    if not plan:
        raise ValueError('请先准备改期计划')
    chapter=next((c for c in plan['chapters'] if c['state']!='verified'),None)
    if chapter is None:
        plan.update(state='completed',completed_at=now())
        await save_plan(db,wb,release)
        return {'revision':wb.revision,'completed':True}
    if chapter['state']!='ready':
        raise ValueError('上次改期结果不明确，请先核对；不会自动重试')
    entry=release['chapters'][chapter['number']-1]
    conn,content=await inputs(db,wb,project)
    started=False
    responses=[]
    try:
        async with author_page(conn.encrypted_session) as page:
            rows,volumes=await inventory(page,release)
            by_id=validate_inventory(rows,volumes,release,content)
            remote=by_id[entry['remote_id']]
            if remote['display_status']!=10 or remote.get('cant_modify_reason') or int(remote.get('timer_time') or 0)!=chapter['old_timer_time']:
                raise ValueError('目标章节不再是原来的待发布状态，未改期')
            target=datetime.fromisoformat(chapter['scheduled_at'])
            if target<=datetime.now(BEIJING):
                raise ValueError('目标改期时间已过期')
            destination=target.date()
            day_words=sum(r['word_number'] for r in rows if str(r['item_id'])!=entry['remote_id']
                          and str(r.get('timer_time') or '').isdigit()
                          and datetime.fromtimestamp(int(r['timer_time']),BEIJING).date()==destination)
            if day_words+chapter['words']>10000:
                raise ValueError('目标日现有排期加本章超过一万字，未改期')
            modal,df,tf=await open_timer_dialog(page,entry,datetime.fromtimestamp(chapter['old_timer_time'],BEIJING))
            for field,value in ((df,target.strftime('%Y-%m-%d')),(tf,target.strftime('%H:%M'))):
                await field.fill(value); await field.press('Enter')
                if await field.input_value()!=value:
                    raise ValueError('改期时间输入回读不符')
            button=modal.get_by_role('button',name='确认修改',exact=True)
            if await button.count()!=1 or not await button.is_visible():
                raise ValueError('无法唯一确定改期确认按钮')
            if await modal.get_by_role('switch').get_attribute('aria-checked')!='true':
                raise ValueError('定时开关发生变化')
            chapter.update(state='submission_started',started_at=now(),error='')
            plan['state']='running'
            await save_plan(db,wb,release)
            started=True
            async def capture_response(response):
                if response.request.method=='POST' and urlsplit(response.url).hostname=='fanqienovel.com' and '/api/author/' in response.url:
                    try:
                        result=await response.json()
                        responses.append({'path':urlsplit(response.url).path,'http_status':response.status,'code':result.get('code')})
                    except Exception:
                        pass
            page.on('response',capture_response)
            await button.click(no_wait_after=True)
            await modal.wait_for(state='hidden',timeout=30000)
            rows,_,volumes=await adapter().fetch_chapter_items(page,release['book_id'])
            remote=next((r for r in rows if str(r['item_id'])==entry['remote_id']),None)
            if not remote:
                raise ValueError('改期后未找到目标章节')
            verified_schedule_receipt(remote,{**entry,'scheduled_at':chapter['scheduled_at'],'timer_time':chapter['timer_time']},entry['remote_id'])
            verify_chapter_volume(remote,entry)
            apply_verified(release,chapter,responses)
            await save_plan(db,wb,release)
            return {'revision':wb.revision,'number':chapter['number'],'state':'verified','completed':plan['state']=='completed'}
    except Exception as exc:
        chapter.update(state='uncertain' if started else 'ready',error=str(exc)[:250] if isinstance(exc,(ValueError,PublisherError)) else type(exc).__name__,responses=responses)
        plan['state']='paused'
        await save_plan(db,wb,release)
        raise ValueError(f"第{chapter['number']}章改期未完成：{chapter['error']}；已保留回执") from exc


def apply_verified(release, chapter, responses=None):
    entry=release['chapters'][chapter['number']-1]
    entry.setdefault('schedule_history',[]).append({k:entry.get(k) for k in ('scheduled_at','timer_time','schedule_verified','checked_at')})
    entry.update(scheduled_at=chapter['scheduled_at'],timer_time=chapter['timer_time'],schedule_verified=True,
                 schedule_executed=False,schedule_changed_at=now(),checked_at=now())
    chapter.update(state='verified',verified_at=now(),error='',responses=responses or chapter.get('responses',[]))
    plan=release['reschedule']
    plan['state']='completed' if all(c['state']=='verified' for c in plan['chapters']) else 'running'
    daily,monthly=defaultdict(int),defaultdict(int)
    for e in release['chapters']:
        if e.get('scheduled_at'):
            daily[e['scheduled_at'][:10]]+=e['characters_including_punctuation']
            monthly[e['scheduled_at'][:7]]+=e['characters_including_punctuation']
    release.update(daily_characters=dict(sorted(daily.items())),monthly_characters=dict(sorted(monthly.items())))
    if plan['state']=='completed':
        plan['completed_at']=now()


async def reconcile(db,wb,project):
    release=deepcopy(wb.state.get('release') or {})
    plan=release.get('reschedule')
    if not plan:
        raise ValueError('尚无改期计划')
    conn,content=await inputs(db,wb,project)
    async with author_page(conn.encrypted_session) as page:
        rows,volumes=await inventory(page,release)
    for chapter in plan['chapters']:
        if chapter['state'] not in ('submission_started','uncertain'):
            continue
        e=release['chapters'][chapter['number']-1]
        row=next((r for r in rows if str(r['item_id'])==e['remote_id']),None)
        if row and str(row.get('timer_time'))==str(chapter['timer_time']):
            verified_schedule_receipt(row,{**e,'scheduled_at':chapter['scheduled_at'],'timer_time':chapter['timer_time']},e['remote_id'])
            verify_chapter_volume(row,e)
            apply_verified(release,chapter)
        else:
            raise ValueError('上次改期尚未回读到目标时间，保持未知状态，不自动重试')
    validate_inventory(rows,volumes,release,content)
    plan['last_inventory_at']=now()
    await save_plan(db,wb,release)
    return {'revision':wb.revision,'state':plan['state'],'verified':sum(c['state']=='verified' for c in plan['chapters'])}
