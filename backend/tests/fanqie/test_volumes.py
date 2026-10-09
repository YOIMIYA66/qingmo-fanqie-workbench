import pytest
from app.services.fanqie_volumes import validate_volume_plan, validate_remote_volumes, verify_chapter_volume
from app.services.fanqie_volumes import finish_editor_guide, select_editor_volume, apply_volume_mapping, require_creatable_volume, ensure_native_volume
from playwright.async_api import async_playwright


PLAN=[{'name':'第一卷：相识','first':1,'last':12},{'name':'第二卷：相恋','first':13,'last':24}]


def test_progressive_creation_respects_platform_empty_volume_limit():
    specs=[*PLAN,{'name':'第三卷：相伴','first':25,'last':36}]
    remote=[{'volume_id':'1','volume_name':PLAN[0]['name'],'item_count':9},
            {'volume_id':'2','volume_name':PLAN[1]['name'],'item_count':0}]
    with pytest.raises(ValueError,match='多个空卷'):
        require_creatable_volume(remote,specs,25)
    remote[1]['item_count']=12
    assert require_creatable_volume(remote,specs,25)==specs[2]
    with pytest.raises(ValueError,match='首章'):
        require_creatable_volume(remote,specs,26)
    plan={'chapters':[{'number':n} for n in range(1,37)]}
    apply_volume_mapping(plan,specs,remote,'test')
    assert plan['volume_setup']['state']=='progressive'
    assert plan['chapters'][12]['volume_id']=='2'
    assert plan['chapters'][24]['volume_id']==''
    remote.append({'volume_id':'3','volume_name':specs[2]['name'],'item_count':0})
    apply_volume_mapping(plan,specs,remote,'test')
    assert plan['volume_setup']['state']=='verified'
    assert plan['chapters'][35]['volume_id']=='3'


@pytest.mark.asyncio
async def test_existing_volume_after_restart_is_reused_without_creation(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.services import fanqie_volumes
    remote=[{'volume_id':str(i),'volume_name':v['name'],'item_count':12 if i==1 else 0} for i,v in enumerate(PLAN,1)]
    adapter=SimpleNamespace(fetch_chapter_items=AsyncMock(return_value=([],None,remote)))
    monkeypatch.setattr(fanqie_volumes,'adapter',lambda:adapter)
    # None has no click methods: successful reuse proves no blind repeated create.
    assert await ensure_native_volume(None,'123',PLAN,13)==remote


def test_volume_plan_requires_complete_contiguous_coverage():
    validate_volume_plan(PLAN,24)
    with pytest.raises(ValueError,match='不重叠'):
        validate_volume_plan([PLAN[0],{**PLAN[1],'first':12}],24)
    with pytest.raises(ValueError,match='不重叠'):
        validate_volume_plan([PLAN[0],{**PLAN[1],'first':14}],24)


def test_existing_volumes_and_chapters_cannot_be_silently_reassigned():
    remote=[{'volume_name':'第一卷：相识'}]
    validate_remote_volumes(remote,PLAN,[{'pos':1,'volume_name':'第一卷：相识'}])
    with pytest.raises(ValueError,match='其他卷'):
        validate_remote_volumes(remote,PLAN,[{'pos':13,'volume_name':'第一卷：相识'}])
    with pytest.raises(ValueError,match='连续前缀'):
        validate_remote_volumes([{'volume_name':'已有其他卷'}],PLAN,[])


def test_volume_identity_requires_both_id_and_name():
    entry={'volume_id':'2','volume_name':'第二卷：相恋'}
    verify_chapter_volume({'volume_id':'2','volume_name':'第二卷：相恋'},entry)
    with pytest.raises(ValueError,match='所属分卷'):
        verify_chapter_volume({'volume_id':'1','volume_name':'第二卷：相恋'},entry)
    with pytest.raises(ValueError,match='所属分卷'):
        verify_chapter_volume({'volume_id':'2','volume_name':'第一卷：相识'},entry)


@pytest.mark.asyncio
async def test_editor_guide_is_completed_before_volume_selection_without_publishing():
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        try:
            page=await browser.new_page()
            await page.set_content('''
                <div class="ProseMirror" spellcheck="false" contenteditable="true" style="min-height:20px"></div>
                <div id="___reactour"><div class="publish-guide-footer"><button onclick="step()">下一步</button></div></div>
                <button onclick="window.published=true">下一步</button>
                <div class="publish-maintain-volume"><div class="muye-link-text" onclick="openVolumes()">
                    <span class="publish-header-volume-name">第一卷：相识</span></div></div>
                <div class="editor-volume" style="display:none">
                    <div class="editor-volume-list-item-normal"><span onclick="window.choice=this.textContent">第二卷：相恋</span></div>
                    <div class="editor-volume-footer-buttons"><button onclick="choose()">确定</button></div>
                </div>
                <script>
                    window.guideStep=0;window.published=false;window.guideDone=false;
                    function step(){if(++window.guideStep===3){window.guideDone=true;document.getElementById('___reactour').remove();}}
                    function openVolumes(){if(window.guideDone)document.querySelector('.editor-volume').style.display='block';}
                    function choose(){document.querySelector('.publish-header-volume-name').textContent=window.choice;document.querySelector('.editor-volume').style.display='none';}
                </script>
            ''')
            await finish_editor_guide(page)
            await select_editor_volume(page,'第二卷：相恋')
            assert await page.locator('.publish-header-volume-name').inner_text()=='第二卷：相恋'
            assert await page.evaluate('window.guideStep')==3
            assert not await page.evaluate('window.published')
        finally:
            await browser.close()
