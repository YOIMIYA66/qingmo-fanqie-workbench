"""The native feature announcement can cover the first chapter's clock."""
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import async_playwright

from app.services import fanqie_reschedule as sched
from app.services.fanqie_schedule import BEIJING


@pytest.mark.asyncio
async def test_dismisses_known_announcement_before_opening_timer(monkeypatch):
    monkeypatch.setattr(sched, 'select_management_volume', AsyncMock())
    async with async_playwright() as runtime:
        browser = await runtime.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            page.set_default_timeout(1500)
            await page.set_content('''
                <style>
                .chapter-setting-wrap-tips {position:fixed;inset:0;z-index:100;background:white}
                </style>
                <table><tr><td><a href="/publish/123/">第60章 测试</a></td><td>
                <span class="chapter-table-timing"><i class="tomato-clock"
                  onclick="document.querySelector('.arco-modal').style.display='block'">时钟</i></span>
                </td></tr></table>
                <span class="chapter-setting-wrap-tips">
                  <div class="chapter-setting-wrap-tips-typo-subtitle">新增「读者纠错」功能</div>
                  <button onclick="this.parentElement.remove()">我知道了</button>
                </span>
                <div class="arco-modal" style="display:none">
                  <div class="arco-modal-title">修改定时</div>
                  <div class="publish-confirm-card"><div class="card-content-line-control">第60章 测试</div></div>
                  <button role="switch" aria-checked="true">定时</button>
                  <input placeholder="请选择日期" value="2026-11-04">
                  <input placeholder="请选择时间" value="08:00">
                  <button onclick="document.body.dataset.confirmed='true'">确认修改</button>
                </div>
            ''')
            modal, df, tf = await sched.open_timer_dialog(
                page, dict(number=60, title='测试', remote_id='123', volume_name='第五卷：测试'),
                datetime(2026, 11, 4, 8, tzinfo=BEIJING),
            )
            assert await modal.is_visible()
            assert await df.input_value() == '2026-11-04'
            assert await tf.input_value() == '08:00'
            assert await page.locator('.chapter-setting-wrap-tips').count() == 0
            assert await page.locator('body').get_attribute('data-confirmed') is None
        finally:
            await browser.close()
