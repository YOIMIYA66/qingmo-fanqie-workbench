"""Dedicated browser sessions, encrypted at rest, never exposed as model tools."""
import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from cryptography.fernet import Fernet

from app.config import DATA_DIR


class PublisherError(RuntimeError):
    pass


def session_cipher():
    key_path = DATA_DIR / "fanqie-session.key"
    try:
        with key_path.open("xb") as f:
            f.write(Fernet.generate_key())
        os.chmod(key_path, 0o600)
    except FileExistsError:
        pass
    return Fernet(key_path.read_bytes())


def encrypt_session(state):
    return session_cipher().encrypt(json.dumps(state).encode()).decode()


def decrypt_session(value):
    try:
        return json.loads(session_cipher().decrypt(value.encode()))
    except Exception as exc:
        raise PublisherError("登录会话无法解密，请重新登录番茄") from exc


def adapter():
    # Optional dependency: the rest of the workbench works without a browser.
    from app.vendor.fanqie_publisher import upstream
    return upstream


@asynccontextmanager
async def author_page(encrypted_session):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context(storage_state=decrypt_session(encrypted_session), locale="zh-CN")
            context.set_default_timeout(20000)
            page = await context.new_page()
            yield page
        finally:
            await browser.close()


async def read_books(page):
    up = adapter()
    await page.goto(up.BOOK_MANAGE_URL, wait_until="domcontentloaded")
    try:
        await page.locator('a[href*="chapter-manage/"]').first.wait_for(timeout=20000)
    except Exception as exc:
        raise PublisherError("未读取到作品：请先在番茄创建作品，或重新登录") from exc
    books = await page.evaluate(up.BOOKS_JS)
    return [{"book_id": str(b["bookId"]), "book_name": str(b["name"])} for b in books
            if str(b.get("bookId", "")).isdigit()]


@dataclass
class LoginWindow:
    runtime: object
    browser: object
    context: object
    page: object
    started: float


class LoginManager:
    def __init__(self):
        self.windows = {}
        self.lock = asyncio.Lock()

    async def close(self, user_id):
        window = self.windows.pop(user_id, None)
        if window:
            try:
                await window.browser.close()
            finally:
                await window.runtime.stop()

    async def start(self, user_id):
        from playwright.async_api import async_playwright
        async with self.lock:
            await self.close(user_id)
            runtime = await async_playwright().start()
            try:
                browser = await runtime.chromium.launch(headless=False)
                context = await browser.new_context(locale="zh-CN")
                page = await context.new_page()
                await page.goto("https://fanqienovel.com/main/writer/book-manage", wait_until="domcontentloaded")
                self.windows[user_id] = LoginWindow(runtime, browser, context, page, time.monotonic())
            except Exception:
                await runtime.stop()
                raise PublisherError("无法打开登录浏览器，请安装 Chromium 并在本机运行后端") from None

    async def finish(self, user_id):
        async with self.lock:
            window = self.windows.get(user_id)
            if not window:
                raise PublisherError("请先打开登录窗口")
            books = await read_books(window.page)
            encrypted = encrypt_session(await window.context.storage_state())
            await self.close(user_id)
            return encrypted, books

    async def expire(self):
        async with self.lock:
            for uid, window in list(self.windows.items()):
                if time.monotonic() - window.started > 900:
                    await self.close(uid)

    async def shutdown(self):
        for uid in list(self.windows):
            await self.close(uid)


login_manager = LoginManager()


def remote_matches(row, item):
    title = str(row.get("title", "")).strip()
    title = re.sub(r"^第\s*\d+\s*章\s*", "", title).strip()
    return title == item.title.strip() and int(row.get("pos", 0)) == item.chapter_number


def receipt(row):
    up = adapter()
    status = up._DISPLAY_STATUS_TEXT.get(row.get("display_status")) or row.get("cant_modify_reason") or f"平台状态 {row.get('display_status')}"
    return {"remote_id": str(row["item_id"]), "remote_status": str(status)[:200]}


class FanqiePublisher:
    def __init__(self, encrypted_session, book_id):
        if not str(book_id).isdigit():
            raise PublisherError("请先选择番茄作品")
        self.session = encrypted_session
        self.book_id = book_id

    async def books(self):
        async with author_page(self.session) as page:
            return await read_books(page)

    async def verify_book(self, page):
        books = await read_books(page)
        if not any(b["book_id"] == self.book_id for b in books):
            raise PublisherError("所选作品不在当前番茄账号中，请重新绑定")

    async def inspect(self, item):
        async with author_page(self.session) as page:
            await self.verify_book(page)
            rows, _, _ = await adapter().fetch_chapter_items(page, self.book_id)
            return [receipt(row) for row in rows if remote_matches(row, item)]

    async def publish(self, item, on_receipt, *, scheduled_at=None):
        up = adapter()
        async with author_page(self.session) as page:
            await self.verify_book(page)
            rows, _, _ = await up.fetch_chapter_items(page, self.book_id)
            if any(int(row.get("pos", 0)) == item.chapter_number for row in rows):
                raise PublisherError("番茄已有相同章节位置，请核对后继续；未执行提交")
            # Preserve chapter order and avoid accidentally appending across gaps.
            if len(rows) != item.chapter_number - 1:
                raise PublisherError("本地章节序号与番茄已有章节数不衔接；未执行提交")
            await page.goto(up.NEW_CHAPTER_URL_TPL.format(book_id=self.book_id), wait_until="domcontentloaded")
            if scheduled_at is not None:
                from app.services.fanqie_editor import fill_verified_editor
                await up.wait_for_editor_ready(page, draft_action="继续编辑")
                await fill_verified_editor(page, item.chapter_number, item.title, item.content)
            else:
                await up.wait_for_editor_ready(page)
                await up.fill_chapter(page, str(item.chapter_number), item.title, item.content)
            await up._navigate_to_publish_settings(page, use_ai=True)
            # Read back the declaration, fail closed if a platform change hides it.
            ai_marked = await page.evaluate("""() => {
                for (const el of document.querySelectorAll('label, span')) {
                    if (el.textContent.trim() !== '是') continue;
                    let p = el;
                    for (let n=0; p && n<6; n++, p=p.parentElement) {
                        if (!p.textContent.includes('是否使用AI')) continue;
                        const checked = p.querySelector('input[type=radio]:checked');
                        if (checked && (checked.closest('label')?.textContent.trim() === '是')) return true;
                    }
                }
                return false;
            }""")
            if not ai_marked:
                raise PublisherError("无法确认“使用 AI 创作”已选中，已停止提交")
            if scheduled_at is not None:
                from app.services.fanqie_schedule import configure_native_schedule
                await configure_native_schedule(page, scheduled_at)
                from app.services.fanqie_editor import read_editor
                from app.services.fanqie_schedule import normalize_editor_text
                current = await read_editor(page)
                if current['title'] != item.title or normalize_editor_text(current['content']) != normalize_editor_text(item.content):
                    raise PublisherError('发布设置打开后正文发生变化，未提交')
            # Scheduled submissions click once; an uncertain response needs reconciliation.
            if scheduled_at is not None:
                from app.services.fanqie_editor import submit_once
                await up._check_daily_limit(page)
                remote_id = await submit_once(page)
            else:
                async with page.expect_response(lambda r: "/api/author/publish_article/" in r.url and r.request.method == "POST", timeout=45000) as response_info:
                    await up._submit_confirm_publish(page)
                response = await response_info.value
                body = await response.json()
                if body.get("code") != 0:
                    raise PublisherError("番茄未接受提交，请在平台检查字数限制或审核提示")
                remote_id = str((body.get("data") or {}).get("item_id") or "")
                if not remote_id.isdigit():
                    raise PublisherError("提交返回缺少章节 ID，需要人工核对")
            await on_receipt(remote_id)
            rows, _, _ = await up.fetch_chapter_items(page, self.book_id)
            match = next((row for row in rows if str(row.get("item_id")) == remote_id and remote_matches(row, item)), None)
            if match is None:
                raise PublisherError("已收到提交回执，章节列表尚未确认，请稍后核对")
            result = receipt(match)
            if scheduled_at is not None:
                from app.services.fanqie_schedule import verified_schedule_receipt
                expected = {'number':item.chapter_number, 'title':item.title,
                            'timer_time':int(scheduled_at.timestamp()),
                            'scheduled_at':scheduled_at.isoformat()}
                result.update(verified_schedule_receipt(match, expected, remote_id))
            return result
