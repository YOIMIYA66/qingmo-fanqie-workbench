from datetime import datetime, timedelta
import pytest
from playwright.async_api import async_playwright
from app.services.fanqie_schedule import BEIJING, configure_native_schedule


@pytest.mark.asyncio
async def test_native_toggle_does_not_click_unrelated_switch():
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        try:
            page=await browser.new_page()
            await page.set_content('''<div role="dialog">发布设置
              <section><span>是否使用AI</span><button id="ai" role="switch" aria-checked="false" onclick="this.setAttribute('aria-checked','true')">AI</button></section>
              <section><span>定时发布</span><button id="schedule" role="switch" aria-checked="false" onclick="this.setAttribute('aria-checked','true')">定时</button></section>
              <input placeholder="请选择日期"><input placeholder="请选择时间">
            </div>''')
            when=(datetime.now(BEIJING)+timedelta(days=2)).replace(hour=8,minute=0,second=0,microsecond=0)
            await configure_native_schedule(page,when)
            assert await page.locator('#ai').get_attribute('aria-checked')=='false'
            assert await page.locator('#schedule').get_attribute('aria-checked')=='true'
            assert await page.locator('input[placeholder="请选择日期"]').input_value()==when.strftime('%Y-%m-%d')
            assert await page.locator('input[placeholder="请选择时间"]').input_value()=='08:00'
            # No fallback to the remaining unrelated switch if the label changes.
            await page.locator('#schedule').evaluate("e=>e.closest('section').remove()")
            with pytest.raises(ValueError,match='uniquely'):
                await configure_native_schedule(page,when)
            assert await page.locator('#ai').get_attribute('aria-checked')=='false'
        finally:
            await browser.close()
