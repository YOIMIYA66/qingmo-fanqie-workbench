"""Native volume management for an already prepared, paused release."""
from copy import deepcopy
import re

from app.models.fanqie import FanqieConnection
from app.services.fanqie_publisher import adapter, author_page, read_books


def validate_volume_plan(volumes, chapter_count):
    numbers = []
    for v in volumes:
        if not re.fullmatch(r'第[^：]+卷：.{1,16}', v['name']):
            raise ValueError('卷名请包含“第几卷：”，正文卷名最多16字')
        if v['last'] < v['first']:
            raise ValueError('分卷章节范围无效')
        numbers.extend(range(v['first'], v['last']+1))
    if numbers != list(range(1, chapter_count+1)) or len({v['name'] for v in volumes}) != len(volumes):
        raise ValueError('分卷必须按顺序、不重叠地覆盖整本书')


def validate_remote_volumes(remote, planned, rows):
    names = [v['volume_name'] for v in remote]
    if not remote or names != [v['name'] for v in planned[:len(remote)]]:
        raise ValueError('远端分卷不是当前计划的连续前缀，未修改或删除任何卷')
    for row in rows:
        n = int(row['pos'])
        target = next((v for v in planned if v['first'] <= n <= v['last']), None)
        if not target or target['name'] != row['volume_name']:
            raise ValueError(f'第 {n} 章已在其他卷，需先核对；不会自动移动')


async def configure_volumes(db, wb, project, specs):
    from app.services.fanqie_release import now
    if wb.run_status != 'paused' or not wb.state.get('release'):
        raise ValueError('请先暂停精修稿发布计划')
    plan = deepcopy(wb.state['release'])
    if any(e['state'] not in ('ready','verified','accepted_pending_readback') for e in plan['chapters']):
        raise ValueError('存在进行中或不明确的提交')
    validate_volume_plan(specs, len(plan['chapters']))
    conn = await db.get(FanqieConnection, project.user_id)
    if not conn:
        raise ValueError('请先连接番茄')
    async with author_page(conn.encrypted_session) as page:
        books = await read_books(page)
        if not any(b['book_id']==plan['book_id'] and b['book_name']==plan['book_name'] for b in books):
            raise ValueError('作品不匹配')
        rows, _, remote = await adapter().fetch_chapter_items(page, plan['book_id'])
        validate_remote_volumes(remote, specs, rows)
        # Fanqie permits only one empty volume. Create later volumes when their
        # first chapter is reached, after the preceding volume has content.
        mapped=apply_volume_mapping(plan,specs,remote,now())
        wb.state={**wb.state,'release':plan};wb.revision+=1;wb.error=''
        await db.commit()
        return {'revision':wb.revision,'volumes':mapped}


def apply_volume_mapping(plan, specs, remote, checked_at):
    ids={v['volume_name']:str(v['volume_id']) for v in remote}
    mapped=[{**v,'volume_id':ids.get(v['name'],'')} for v in specs]
    for entry in plan['chapters']:
        target=next(v for v in mapped if v['first']<=entry['number']<=v['last'])
        entry.update(volume_id=target['volume_id'],volume_name=target['name'])
    plan.update(volumes=mapped,volume_setup={
        'state':'verified' if len(remote)==len(specs) else 'progressive',
        'remote_count':len(remote),'checked_at':checked_at})
    return mapped


def require_creatable_volume(remote, specs, number):
    target=next(v for v in specs if v['first']<=number<=v['last'])
    if number!=target['first'] or len(remote)>=len(specs) or specs[len(remote)]['name']!=target['name']:
        raise ValueError('仅能在当前连续计划的首章创建下一卷')
    if any(not int(v.get('item_count',0)) for v in remote):
        raise ValueError('平台不支持多个空卷，请先完成已有分卷的章节')
    return target


async def ensure_native_volume(page, book_id, specs, number):
    rows, _, remote=await adapter().fetch_chapter_items(page,book_id)
    validate_remote_volumes(remote,specs,rows)
    target=next(v for v in specs if v['first']<=number<=v['last'])
    if any(v['volume_name']==target['name'] for v in remote):
        return remote
    target=require_creatable_volume(remote,specs,number)
    original={str(r['item_id']):int(r['pos']) for r in rows}
    await page.get_by_role('button',name='编辑分卷',exact=True).click()
    await page.get_by_text('新建分卷',exact=True).click()
    field=page.get_by_placeholder('请输入分卷名字',exact=True)
    if await field.count()!=1:
        raise ValueError('无法唯一确定新分卷输入框')
    await field.fill(target['name'].split('：',1)[1])
    confirm=page.locator('.chapter-volume-list-item-edit .tomato-confirm')
    if await confirm.count()!=1:
        raise ValueError('无法唯一确定分卷保存按钮')
    async with page.expect_response(lambda r:'/api/author/volume/add_volume/v0' in r.url and r.request.method=='POST',timeout=20000) as pending:
        await confirm.click()
    saved=await (await pending.value).json()
    if saved.get('code')!=0:
        raise ValueError(f"平台未保存分卷（{saved.get('code')}）：{saved.get('message')}")
    await page.locator('.chapter-volume-list-item-edit').wait_for(state='hidden')
    await page.locator('.chapter-volume-footer-buttons button').filter(has_text=re.compile(r'^确定$')).click()
    await page.locator('.byte-modal-content').wait_for(state='hidden')
    previous_count=len(remote)
    rows, _, remote=await adapter().fetch_chapter_items(page,book_id)
    validate_remote_volumes(remote,specs,rows)
    if len(remote)!=previous_count+1 or remote[-1]['volume_name']!=target['name']:
        raise ValueError('新分卷尚未正确回读，请先核对，不会盲目重建')
    if {str(r['item_id']):int(r['pos']) for r in rows}!=original:
        raise ValueError('创建分卷期间章节位置改变，请核对')
    return remote


async def select_management_volume(page, name):
    if not await adapter().select_volume(page,name):
        raise ValueError('无法在章节管理中选择目标分卷')
    current = await page.locator('.chapter-select-left .serial-select.byte-select:not(.chapter-status-select) .byte-select-view-value').inner_text()
    if current.strip()!=name:
        raise ValueError('分卷选择回读不一致')


async def finish_editor_guide(page):
    """Finish the real guide; removing its DOM leaves its click handler active."""
    await page.locator('.ProseMirror[spellcheck="false"]').wait_for(state='visible')
    await page.wait_for_timeout(1500)
    for _ in range(5):
        button=page.locator('#___reactour .publish-guide-footer button')
        if not await button.count():
            break
        if await button.count()!=1 or (await button.text_content()).strip() not in ('下一步','完成','知道了','我知道了','开始创作','开始写作'):
            raise ValueError('编辑器引导发生变化，未点击其他按钮')
        await button.evaluate('e=>e.click()')
        await page.wait_for_timeout(600)
    if await page.locator('#___reactour .publish-guide-footer button').count():
        raise ValueError('编辑器引导尚未结束')
    notice=page.locator('.auto-editor-audit-modal').get_by_role('button',name='我知道了',exact=True)
    if await notice.count()==1 and await notice.is_visible():
        await notice.click()


async def select_editor_volume(page, name):
    label=page.locator('.publish-header-volume-name')
    if await label.count()!=1:
        raise ValueError('不能唯一确认编辑器分卷')
    if (await label.inner_text()).strip()==name:
        return
    trigger=page.locator('.publish-maintain-volume .muye-link-text')
    if await trigger.count()!=1:
        raise ValueError('编辑器没有可用的分卷入口')
    await trigger.evaluate('e=>e.click()')
    modal=page.locator('.editor-volume:visible')
    await modal.wait_for(state='visible')
    choice=modal.locator('.editor-volume-list-item-normal').filter(has_text=name)
    if await choice.count()!=1 or (await choice.locator('span').inner_text()).strip()!=name:
        raise ValueError('目标分卷在编辑器中不唯一或不可用')
    await choice.locator('span').click()
    confirm=modal.locator('.editor-volume-footer-buttons button').filter(has_text=re.compile(r'^确定$'))
    if await confirm.count()!=1:
        raise ValueError('不能唯一确定分卷确认按钮')
    await confirm.click()
    await modal.wait_for(state='hidden')
    if (await label.inner_text()).strip()!=name:
        raise ValueError('编辑器选卷回读不一致')


def verify_chapter_volume(row, entry):
    if entry.get('volume_id') and (str(row.get('volume_id'))!=entry['volume_id'] or row.get('volume_name')!=entry['volume_name']):
        raise ValueError('章节所属分卷与计划不一致，已停止')
