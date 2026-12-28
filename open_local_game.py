"""Открыть локальный JupyterLab и оставить окно с игрой.
Токен используется только для локального входа, не выводится в консоль.
"""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright
from jupyter_core.paths import jupyter_runtime_dir


async def main():
    server = json.loads((Path(jupyter_runtime_dir()) / 'jpserver-72364.json').read_text())
    url = server['url'] + 'lab/tree/play_local.ipynb?token=' + server['token']
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path='/home/nbarp/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
            headless=False, chromium_sandbox=True,
        )
        page = await browser.new_page(viewport={'width': 1440, 'height': 1050})
        await page.goto(url, wait_until='domcontentloaded')
        await page.get_by_role('menuitem', name='Run', exact=True).wait_for(timeout=90000)
        await page.locator('.jp-Notebook .jp-CodeCell').first.wait_for(timeout=90000)
        await page.get_by_role('menuitem', name='Run', exact=True).click()
        print('Пункты меню:', await page.locator('.lm-Menu-itemLabel').all_text_contents(), flush=True)
        await page.screenshot(path='jupyter_menu.png')
        await page.locator('.lm-Menu-itemLabel').filter(has_text=__import__('re').compile('^Restart Kernel and Run All Cells')).click()
        await page.locator('.jp-Dialog .jp-mod-accept').click()
        # Lab виртуализирует длинный notebook: прокручиваем к последней ячейке.
        await page.locator('.jp-Notebook').evaluate('(el) => { el.scrollTop = el.scrollHeight; }')
        await page.get_by_role('button', name='Отключиться', exact=True).first.wait_for(timeout=120000)
        await page.get_by_role('button', name='Шаг →', exact=True).first.click()
        await page.get_by_role('button', name='Отключиться', exact=True).first.scroll_into_view_if_needed()
        await page.locator('.jp-OutputArea-output img').first.wait_for(timeout=120000)
        await page.locator('.jp-OutputArea-output img').first.scroll_into_view_if_needed()
        await page.screenshot(path='game_running.png', full_page=False)
        print('Игра запущена: локальный сервер и две панели игроков.', flush=True)
        print('Окно Chromium оставлено открытым для тестирования.', flush=True)
        await page.wait_for_event('close', timeout=0)
        await browser.close()


asyncio.run(main())
