import pytest
from playwright.async_api import async_playwright
from app.services.fanqie_editor import fill_verified_editor, submit_once, read_editor


@pytest.mark.asyncio
async def test_only_main_editor_is_changed_and_existing_draft_is_preserved():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content('''
              <input id="number" value="3"><input placeholder="请输入标题">
              <div class="ProseMirror" contenteditable="true">不应更改的大纲</div>
              <div class="ProseMirror" spellcheck="false" contenteditable="true" style="min-height:30px"></div>
              <div class="ProseMirror" contenteditable="true">不应更改的人物设定</div>
              <script>document.querySelector('[spellcheck=false]').addEventListener('paste', e => {
                e.preventDefault(); e.currentTarget.innerText = e.clipboardData.getData('text/plain');
              });</script>''')
            text = '第一段正文。\n第二段保留顺序。'
            await fill_verified_editor(page, 3, '新标题', text)
            assert await page.locator('.ProseMirror').first.inner_text() == '不应更改的大纲'
            assert await page.locator('.ProseMirror').last.inner_text() == '不应更改的人物设定'
            with pytest.raises(ValueError, match='existing draft'):
                await fill_verified_editor(page, 4, '不能覆盖', '另一章')
            assert await page.locator('[spellcheck=false]').inner_text() == text
            with pytest.raises(ValueError, match='backup'):
                await fill_verified_editor(page, 3, '不能覆盖', '另一章', previous={'title':'新标题','content':'不匹配'})
            assert await page.locator('input[placeholder="请输入标题"]').input_value() == '新标题'
            await fill_verified_editor(page, 3, '审核后标题', '审核后正文', previous={'title':'新标题','content':text})
            assert await page.locator('[spellcheck=false]').inner_text() == '审核后正文'
            await page.locator('#number').evaluate("e => e.insertAdjacentHTML('afterend','<input id=unexpected>')")
            with pytest.raises(ValueError, match='number field'):
                await fill_verified_editor(page, 3, '保持', '保持', previous={'title':'审核后标题','content':'审核后正文'})
            assert await page.locator('[spellcheck=false]').inner_text() == '审核后正文'
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_live_placeholder_and_delayed_deletion_are_not_story_text():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content('''
              <input value="1"><input placeholder="请输入标题" value="旧标题">
              <div class="ProseMirror" spellcheck="false" contenteditable="true">旧正文</div>
              <script>
              const editor=document.querySelector('[spellcheck=false]');
              editor.addEventListener('keydown',e=>{
                if(e.key==='Backspace') {
                  e.preventDefault();
                  setTimeout(()=>{editor.innerHTML='<p><span class="syl-placeholder ProseMirror-widget" ignoreel="true" contenteditable="false">请输入正文</span><br></p>';},80);
                }
              });
              editor.addEventListener('paste',e=>{
                e.preventDefault();editor.innerText=e.clipboardData.getData('text/plain');
              });
              </script>''')
            await fill_verified_editor(page,1,'新标题','完整的新正文。',previous={'title':'旧标题','content':'旧正文'})
            assert (await read_editor(page))['content']=='完整的新正文。'
            await page.locator('[spellcheck=false]').evaluate("e=>e.innerHTML='<p>请输入正文</p>'")
            assert (await read_editor(page))['content']=='请输入正文'
            with pytest.raises(ValueError,match='existing draft'):
                await fill_verified_editor(page,2,'不能覆盖','不同正文')
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_new_editor_commits_scalar_fields_before_body_rerender():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content('''
              <input id="number"><input id="title" placeholder="请输入标题">
              <div class="ProseMirror" spellcheck="false" contenteditable="true" style="min-height:40px"></div>
              <script>
                const committed={number:'',title:''};
                for(const id of ['number','title']) {
                  document.getElementById(id).addEventListener('change',e=>{
                    committed[id]=e.target.value;
                    document.querySelector('[spellcheck=false]').innerText='';
                  });
                }
                document.querySelector('[spellcheck=false]').addEventListener('paste',e=>{
                  e.preventDefault();e.currentTarget.innerText=e.clipboardData.getData('text/plain');
                  for(const id of ['number','title'])document.getElementById(id).value=committed[id];
                });
              </script>''')
            await fill_verified_editor(page,4,'周五见不只是客气','完整正文，不能重复追加。')
            assert await page.locator('#number').input_value()=='4'
            assert (await read_editor(page))=={'title':'周五见不只是客气','content':'完整正文，不能重复追加。'}
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_empty_body_does_not_trigger_platform_clear_all_shortcut():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content('''
              <input id="number"><input placeholder="请输入标题">
              <div class="ProseMirror" spellcheck="false" contenteditable="true" style="min-height:30px"></div>
              <script>
                window.clearAllTriggered=false;
                const body=document.querySelector('[spellcheck=false]');
                body.addEventListener('keydown',e=>{
                  if(e.key==='Backspace') {
                    window.clearAllTriggered=true;
                    document.querySelectorAll('input').forEach(el=>el.value='');
                  }
                });
                body.addEventListener('paste',e=>{
                  e.preventDefault();body.innerText=e.clipboardData.getData('text/plain');
                });
              </script>''')
            await fill_verified_editor(page,4,'周五见不只是客气','完整的一章正文。')
            assert not await page.evaluate('window.clearAllTriggered')
            assert (await read_editor(page))['title']=='周五见不只是客气'
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_submit_sends_one_post_and_requires_identity_in_receipt():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            calls = []
            async def respond(route):
                calls.append(route.request.method)
                body = '{"code":0,"data":{"item_id":"123"}}' if len(calls)==1 else '{"code":0,"data":{}}'
                await route.fulfill(status=200,content_type='application/json',body=body)
            await page.route('https://fanqienovel.com/api/author/publish_article/v0/',respond)
            await page.set_content('''<button onclick="fetch('https://fanqienovel.com/api/author/publish_article/v0/',{method:'POST'})">确认提交</button>''')
            assert await submit_once(page) == '123'
            assert calls == ['POST']
            with pytest.raises(ValueError, match='chapter ID'):
                await submit_once(page)
            assert calls == ['POST','POST']
            await page.locator('button').evaluate("e => e.insertAdjacentHTML('afterend','<button>确认发布</button>')")
            with pytest.raises(ValueError, match='uniquely'):
                await submit_once(page)
            assert calls == ['POST','POST']
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_replacement_does_not_depend_on_editor_select_all_shortcut():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content('''
              <input value="1"><input placeholder="请输入标题" value="原标题">
              <div class="ProseMirror" spellcheck="false" contenteditable="true"><p>旧正文第一段。</p><p>旧正文第二段。</p></div>
              <div class="ProseMirror" contenteditable="true">旁边的大纲不可更改</div>
              <script>
                const body=document.querySelector('[spellcheck=false]');
                body.addEventListener('keydown',e=>{
                  if(e.key.toLowerCase()==='a' && (e.ctrlKey||e.metaKey)) e.preventDefault();
                });
                body.addEventListener('paste',e=>{
                  e.preventDefault();body.innerText=e.clipboardData.getData('text/plain');
                });
              </script>''')
            before=await read_editor(page)
            await fill_verified_editor(page,1,'原标题','完整替换后的两段。\n贺思宁来了。',previous=before)
            assert (await read_editor(page))['content']=='完整替换后的两段。\n贺思宁来了。'
            assert await page.locator('.ProseMirror').last.inner_text()=='旁边的大纲不可更改'
        finally:
            await browser.close()
