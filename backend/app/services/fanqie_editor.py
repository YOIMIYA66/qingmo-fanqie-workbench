"""Narrow chapter-body editing with complete readback before submission."""
import re
from app.services.fanqie_schedule import normalize_editor_text

BODY = '.ProseMirror[spellcheck="false"]'
TITLE = 'input[placeholder="请输入标题"]'
_PLACEHOLDER = '.syl-placeholder.ProseMirror-widget[contenteditable="false"][ignoreel="true"]'
_SET_INPUT = '''(element, value) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(element, value);
    element.dispatchEvent(new Event('input', {bubbles:true}));
    element.dispatchEvent(new Event('change', {bubbles:true}));
}'''


async def read_editor(page):
    body = page.locator(BODY)
    title = page.locator(TITLE)
    await body.wait_for(state='visible', timeout=30000)
    await title.wait_for(state='visible', timeout=30000)
    if await body.count() != 1 or await title.count() != 1:
        raise ValueError('Chapter editor is ambiguous')
    # The real empty editor includes a non-editable "请输入正文" widget.
    # Ignore only that identified UI node; identical words in a paragraph are text.
    content = await body.evaluate('''(editor, placeholder) => {
        const copy = editor.cloneNode(true);
        copy.querySelectorAll(placeholder).forEach(el => el.remove());
        return copy.textContent.trim() ? editor.innerText : '';
    }''', _PLACEHOLDER)
    return {'title': await title.input_value(), 'content': content}


async def fill_verified_editor(page, number, title, content, *, previous=None):
    """Refuse an occupied new editor; an edit requires the exact previous text.

    Caller must wait for hydration on an existing editor before calling. This
    function does not dismiss dialogs, choose an arbitrary ProseMirror instance,
    save a draft or submit a publication.
    """
    current = await read_editor(page)
    if previous is None:
        if current['title'].strip() or normalize_editor_text(current['content']):
            raise ValueError('New chapter editor contains an existing draft')
    elif (current['title'].strip() != previous['title'].strip()
          or normalize_editor_text(current['content']) != normalize_editor_text(previous['content'])):
        raise ValueError('Existing chapter differs from the reviewed backup')
    number_field = page.locator('input:visible')
    # The live number field has no stable placeholder. A unique visible input
    # other than the known title is required; no first-input fallback is allowed.
    candidates = []
    for field in await number_field.all():
        if await field.evaluate('e => e.type') == 'text' and await field.get_attribute('placeholder') != '请输入标题':
            candidates.append(field)
    if len(candidates) != 1:
        raise ValueError('Cannot uniquely identify the chapter number field')
    number_input = candidates[0]
    body = page.locator(BODY)
    title_input = page.locator(TITLE)
    if normalize_editor_text(current['content']):
        # Select the exact body range. The platform's select-all shortcut can
        # leave its editor selection out of sync even when text looks selected.
        await body.evaluate('''editor => {
            editor.focus();
            const range = document.createRange();
            range.selectNodeContents(editor);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
        }''')
        await page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        selected = await body.evaluate('''editor => {
            const selection = window.getSelection();
            return {inside: editor.contains(selection.anchorNode) && editor.contains(selection.focusNode),
                    content: selection.toString()};
        }''')
        if not selected['inside'] or normalize_editor_text(selected['content']) != normalize_editor_text(current['content']):
            raise ValueError('Chapter body selection does not match the reviewed text')
        await page.keyboard.press('Backspace')
        # Wait for a single deletion to commit; never append over old text.
        try:
            await page.wait_for_function('''([selector, placeholder]) => {
                const editor = document.querySelector(selector);
                if (!editor) return false;
                const copy = editor.cloneNode(true);
                copy.querySelectorAll(placeholder).forEach(el => el.remove());
                return !copy.textContent.trim();
            }''', arg=[BODY, _PLACEHOLDER], timeout=5000)
        except Exception as exc:
            raise ValueError('Chapter body was not cleared') from exc
    # An empty new draft has nothing to delete. The live editor's clear-all
    # shortcut also resets chapter metadata, so never send it to an empty body.
    await number_input.evaluate(_SET_INPUT, str(number))
    await title_input.evaluate(_SET_INPUT, title)
    # Metadata updates remount the body of a new draft. Let that render finish
    # before pasting; writing metadata after the paste can discard the new body.
    await page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    await body.evaluate('''(editor, text) => {
        editor.focus();
        const data = new DataTransfer();
        data.setData('text/plain', text);
        editor.dispatchEvent(new ClipboardEvent('paste', {
            clipboardData: data, bubbles: true, cancelable: true
        }));
    }''', content)
    await page.wait_for_function(r'''([selector, expected]) => {
        const normalize = value => value.replace(/\r\n/g, '\n').replace(/\u00a0/g, ' ')
            .split('\n').map(line => line.trim()).filter(Boolean).join('\n');
        const editor = document.querySelector(selector);
        return editor && normalize(editor.innerText) === normalize(expected);
    }''', arg=[BODY, content], timeout=10000)
    # A DOM paste alone is not enough: wait for the platform's own word count.
    if await page.locator('text=正文字数').count():
        from app.services.fanqie_publisher import adapter
        for _ in range(10):
            await page.wait_for_timeout(500)
            if await adapter()._get_word_count(page) > 0:
                break
        else:
            raise ValueError('Platform word count did not acknowledge the body')
    else:
        await page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    final = await read_editor(page)
    actual_number = await number_input.input_value()
    title_match = final['title'] == title
    body_match = normalize_editor_text(final['content']) == normalize_editor_text(content)
    if actual_number != str(number) or not title_match or not body_match:
        raise ValueError(f'Chapter readback differs: number={actual_number!r}, title_match={title_match}, body_match={body_match}')
    return final


async def submit_once(page):
    """One click and the matching response. A timeout stays uncertain, never retries."""
    button = page.get_by_role('button', name=re.compile(r'^(确认提交|确认发布)$'))
    if await button.count() != 1 or not await button.is_visible():
        raise ValueError('Cannot uniquely identify final publication button')
    async with page.expect_response(lambda r: '/api/author/publish_article/' in r.url and r.request.method == 'POST', timeout=45000) as pending:
        await button.click(no_wait_after=True)
    response = await pending.value
    result = await response.json()
    if result.get('code') != 0:
        raise ValueError('Platform did not accept the publication')
    remote_id = str((result.get('data') or {}).get('item_id') or '')
    if not remote_id.isdigit():
        raise ValueError('Accepted submission has no chapter ID; reconcile before continuing')
    return remote_id
