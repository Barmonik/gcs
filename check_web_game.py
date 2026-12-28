"""Проверка настоящего веб-интерфейса; оставляет окно игры открытым."""
import asyncio
from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path='/home/nbarp/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
            headless=False, chromium_sandbox=True)
        context = await browser.new_context(viewport={'width': 1440, 'height': 1080})
        first = await context.new_page()
        errors = []
        first.on('pageerror', lambda err: errors.append(str(err)))
        await first.goto('http://127.0.0.1:8000')
        await first.get_by_role('button', name='Войти в игру').click()
        await first.wait_for_function("() => /^P[0-9]+$/.test(document.querySelector('#identity').textContent)")
        await first.wait_for_function("() => document.querySelectorAll('#scores tr').length ===1")
        second = await context.new_page()
        await second.goto('http://127.0.0.1:8000')
        await second.get_by_role('button', name='Войти в игру').click()
        await second.wait_for_function("() => document.querySelectorAll('#scores tr').length ===2")
        await first.bring_to_front()
        start = await first.evaluate('state.players.find(p=>p.id===world.id).x')
        await first.keyboard.down('d')
        await first.wait_for_function('(x) => state.players.find(p=>p.id===world.id).x > x+5', arg=start)
        await first.keyboard.up('d')
        await first.mouse.move(800, 400)
        await first.mouse.down()
        await first.wait_for_function('() => state.bullets.length > 0')
        await first.mouse.up()
        await second.get_by_role('button', name='Выйти', exact=True).click()
        await first.wait_for_function("() => document.querySelectorAll('#scores tr').length ===1")
        await second.close()
        await first.bring_to_front()
        await first.screenshot(path='web_game_running.png')
        assert not errors, errors
        print('ГОТОВО: два игрока, движение, стрельба и отключение проверены в браузере.', flush=True)
        print('Окно игры оставлено открытым: http://127.0.0.1:8000', flush=True)
        await first.wait_for_event('close', timeout=0)
        await browser.close()


asyncio.run(main())
