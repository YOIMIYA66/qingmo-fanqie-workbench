from datetime import date, datetime, timezone
import pytest
from app.services.fanqie_schedule import build_schedule, verified_schedule_receipt


def chapters(*numbers, count=2000):
    return [{'number':n,'title':f'标题{n}','content':'字'*count} for n in numbers]


def test_same_time_two_chapters_and_month_rollover():
    p=build_schedule(chapters(3,4,5,6),date(2026,10,31))
    rows=p['chapters']
    assert rows[0]['scheduled_at']==rows[1]['scheduled_at']=='2026-10-31T08:00:00+08:00'
    assert rows[2]['scheduled_at']==rows[3]['scheduled_at']=='2026-11-01T08:00:00+08:00'
    assert p['monthly_characters']=={'2026-10':4000,'2026-11':4000}
    assert datetime.fromtimestamp(rows[0]['timer_time'],timezone.utc).isoformat()=='2026-10-31T00:00:00+00:00'


@pytest.mark.parametrize('numbers',[(1,1),(1,3),(2,1),(0,1)])
def test_duplicate_gap_and_disorder_fail(numbers):
    with pytest.raises(ValueError):build_schedule(chapters(*numbers),date(2026,10,7))


def test_exclusive_daily_limit_including_existing_occupancy():
    with pytest.raises(ValueError,match='Daily'):
        build_schedule(chapters(1,2,count=4000),date(2026,10,7),occupied_days={'2026-10-07':2000})
    assert build_schedule(chapters(1,2,count=4000),date(2026,10,7),occupied_days={'2026-10-07':1999})


def test_monthly_limit_cannot_be_avoided_by_scheduling_different_days():
    with pytest.raises(ValueError,match='Monthly'):
        build_schedule(chapters(1,2,3,4),date(2026,10,7),occupied_months={'2026-10':242000})


def test_beijing_time_must_still_be_future_at_submission():
    now=datetime(2026,10,7,0,0,tzinfo=timezone.utc)
    with pytest.raises(ValueError,match='future'):
        build_schedule(chapters(1,2),date(2026,10,7),now=now)


def test_presence_without_matching_timestamp_does_not_confirm_schedule():
    expected=build_schedule(chapters(3),date(2026,10,7))['chapters'][0]
    row={'item_id':'123','pos':3,'title':'第3章 标题3','display_status':2}
    with pytest.raises(ValueError,match='timestamp'):verified_schedule_receipt(row,expected,'123')
    row['timer_time']=expected['timer_time']+60
    with pytest.raises(ValueError,match='differs'):verified_schedule_receipt(row,expected,'123')
    row['timer_time']=expected['timer_time']
    assert verified_schedule_receipt(row,expected,'123')['schedule_verified']
    row['pos']=4
    with pytest.raises(ValueError,match='identity'):verified_schedule_receipt(row,expected,'123')


def published_schedule():
    expected=build_schedule(chapters(3),date(2026,10,7))['chapters'][0]
    expected['schedule_verified']=True
    row={'item_id':'123','pos':3,'title':'第3章 标题3','display_status':1,
         'timer_time':'','create_time':str(expected['timer_time'])}
    return row,expected


def test_completed_schedule_requires_prior_receipt_and_exact_publication_time():
    row,expected=published_schedule()
    result=verified_schedule_receipt(row,expected,'123',now=datetime(2026,10,8,tzinfo=timezone.utc))
    assert result['schedule_verified'] and result['schedule_executed'] and result['publication_verified']
    assert result['published_at']=='2026-10-07T08:00:00+08:00'


@pytest.mark.parametrize('field,value',[
    ('display_status',2),('timer_time','invalid'),('create_time',''),('create_time','1791331260'),
])
def test_published_status_does_not_hide_missing_or_conflicting_evidence(field,value):
    row,expected=published_schedule();row[field]=value
    with pytest.raises(ValueError):
        verified_schedule_receipt(row,expected,'123',now=datetime(2026,10,8,tzinfo=timezone.utc))


def test_cleared_timer_without_prior_verified_schedule_is_rejected():
    row,expected=published_schedule();expected.pop('schedule_verified')
    with pytest.raises(ValueError,match='timestamp'):
        verified_schedule_receipt(row,expected,'123',now=datetime(2026,10,8,tzinfo=timezone.utc))


def test_future_publication_time_does_not_prove_completed_schedule():
    row,expected=published_schedule()
    with pytest.raises(ValueError,match='publication time'):
        verified_schedule_receipt(row,expected,'123',now=datetime(2026,10,6,tzinfo=timezone.utc))
