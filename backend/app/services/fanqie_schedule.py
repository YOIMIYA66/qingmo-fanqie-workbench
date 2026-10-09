"""Native publication plans. Building a plan never contacts Fanqie."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import re

BEIJING = timezone(timedelta(hours=8))


def content_digest(content):
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def normalize_editor_text(text):
    """Ignore editor-only blank lines, preserving all nonblank text and order."""
    return '\n'.join(line.strip() for line in text.replace('\r\n', '\n').replace('\xa0', ' ').split('\n') if line.strip())


def build_schedule(chapters, first_day: date, *, at=time(8), per_day=2,
                   daily_limit=10000, monthly_limit=250000,
                   occupied_days=None, occupied_months=None, now=None):
    """Limits are exclusive; conservatively count punctuation as characters.

    Occupancy must come from a current platform check for the same book. The
    platform's final word count and account-specific allowance remain authoritative.
    Identical timestamps intentionally preserve a user's two-at-once preference;
    upload order must stay in chapter order.
    """
    if not chapters or per_day < 1 or daily_limit < 1 or monthly_limit < 1:
        raise ValueError('Invalid chapter list or limits')
    numbers = [c['number'] for c in chapters]
    if numbers[0] < 1 or numbers != list(range(numbers[0], numbers[0]+len(numbers))):
        raise ValueError('Chapter numbers must be unique, ordered and contiguous')
    if at.tzinfo is not None or at.second or at.microsecond:
        raise ValueError('Use a local Beijing clock time with minute precision')
    if now is not None and now.tzinfo is None:
        raise ValueError('Current time must include its timezone')
    daily = defaultdict(int, occupied_days or {})
    monthly = defaultdict(int, occupied_months or {})
    if any(v < 0 for v in [*daily.values(), *monthly.values()]):
        raise ValueError('Occupied allowance cannot be negative')
    rows = []
    for offset, c in enumerate(chapters):
        if not c['title'].strip() or not c['content'].strip():
            raise ValueError('Empty title or chapter content')
        day = first_day + timedelta(days=offset//per_day)
        scheduled = datetime.combine(day, at, tzinfo=BEIJING)
        if now is not None and scheduled <= now:
            raise ValueError('Publication time must be in the future')
        count = len(re.sub(r'\s', '', c['content']))
        d, m = day.isoformat(), day.strftime('%Y-%m')
        daily[d] += count; monthly[m] += count
        if daily[d] >= daily_limit:
            raise ValueError(f'Daily limit reached on {d}')
        if monthly[m] >= monthly_limit:
            raise ValueError(f'Monthly limit reached in {m}')
        rows.append({'number':c['number'], 'title':c['title'],
                     'content_sha256':content_digest(c['content']),
                     'characters_including_punctuation':count,
                     'scheduled_at':scheduled.isoformat(),
                     'timer_time':int(scheduled.timestamp())})
    return {'timezone':'Asia/Shanghai', 'chapters_per_day':per_day,
            'time':at.strftime('%H:%M'), 'chapters':rows,
            'daily_characters':dict(sorted(daily.items())),
            'monthly_characters':dict(sorted(monthly.items())),
            'count_method':'non-whitespace characters including punctuation; platform count prevails'}


def verified_schedule_receipt(row, expected, remote_id, *, now=None):
    """A chapter's presence alone does not prove that its schedule was saved."""
    title = re.sub(r'^第\s*\d+\s*章\s*', '', str(row.get('title',''))).strip()
    if (str(row.get('item_id')) != str(remote_id)
            or int(row.get('pos',0)) != expected['number']
            or title != expected['title']):
        raise ValueError('Remote chapter identity or position differs')
    try:
        remote_time = int(row['timer_time'])
    except (KeyError, TypeError, ValueError):
        # Published chapters clear timer_time. Keep the original schedule receipt,
        # but require the platform's publication time to match it exactly.
        if (row.get('timer_time') in ('', None)
                and row.get('display_status') == 1
                and expected.get('schedule_verified') is True):
            try:
                published_time = int(row['create_time'])
                planned_time = int(expected['timer_time'])
            except (KeyError, TypeError, ValueError):
                raise ValueError('Platform did not return a publication timestamp') from None
            current = now if now is not None else datetime.now(BEIJING)
            if current.tzinfo is None:
                raise ValueError('Current time must include a timezone')
            if published_time != planned_time or published_time > int(current.timestamp()):
                raise ValueError('Platform publication time differs from the approved plan')
            return {'remote_id':str(remote_id), 'scheduled_at':expected['scheduled_at'],
                    'display_status':row['display_status'], 'schedule_verified':True,
                    'schedule_executed':True, 'publication_verified':True,
                    'published_at':datetime.fromtimestamp(published_time,BEIJING).isoformat()}
        raise ValueError('Platform did not return a schedule timestamp') from None
    if remote_time != expected['timer_time']:
        raise ValueError('Platform schedule differs from the approved plan')
    return {'remote_id':str(remote_id), 'scheduled_at':expected['scheduled_at'],
            'display_status':row.get('display_status'), 'schedule_verified':True}


_SCHEDULE_SWITCH_JS = """(activate) => {
    const visible = el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0;
    const modals = [...document.querySelectorAll('[role=dialog], .arco-modal')]
        .filter(el => visible(el) && el.textContent.includes('发布设置'));
    const switches = new Set();
    for (const modal of modals) {
        for (const label of modal.querySelectorAll('label,span,div')) {
            if (!visible(label) || label.textContent.trim() !== '定时发布') continue;
            let parent = label.parentElement;
            for (let i=0; parent && modal.contains(parent) && i<4; i++,parent=parent.parentElement) {
                const found = [...parent.querySelectorAll('button[role=switch]')].filter(visible);
                if (found.length > 1) break;
                if (found.length === 1) {switches.add(found[0]); break;}
            }
        }
    }
    if (switches.size !== 1) return {unique:false};
    const sw = [...switches][0];
    if (activate && sw.getAttribute('aria-checked') !== 'true') sw.click();
    return {unique:true, enabled:sw.getAttribute('aria-checked') === 'true'};
}"""


async def configure_native_schedule(page, scheduled_at):
    """Set the labelled native toggle and read both fields back; never submit."""
    if scheduled_at.tzinfo is None:
        raise ValueError('Schedule must include timezone')
    scheduled_at = scheduled_at.astimezone(BEIJING)
    if scheduled_at <= datetime.now(BEIJING):
        raise ValueError('Schedule is no longer in the future')
    result = await page.evaluate(_SCHEDULE_SWITCH_JS, True)
    if not result.get('unique'):
        raise ValueError('Cannot uniquely identify the labelled scheduling control')
    date_field = page.locator("input[placeholder='请选择日期']")
    time_field = page.locator("input[placeholder='请选择时间']")
    await date_field.wait_for(state='visible', timeout=10000)
    if await date_field.count()!=1 or await time_field.count()!=1:
        raise ValueError('Date or time control is ambiguous')
    for field, value in [(date_field,scheduled_at.strftime('%Y-%m-%d')), (time_field,scheduled_at.strftime('%H:%M'))]:
        await field.fill(value)
        await field.press('Enter')
    state = await page.evaluate(_SCHEDULE_SWITCH_JS, False)
    if not state.get('unique') or not state.get('enabled'):
        raise ValueError('Scheduling toggle was not enabled')
    day = (await date_field.input_value()).strip()
    clock = (await time_field.input_value()).strip()
    if day != scheduled_at.strftime('%Y-%m-%d') or clock not in (scheduled_at.strftime('%H:%M'), scheduled_at.strftime('%H:%M:00')):
        raise ValueError('Schedule field readback differs')
