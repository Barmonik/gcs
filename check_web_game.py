"""Браузерная проверка: .venv/bin/python check_web_game.py.
Нужны Playwright и Chromium; отдельный тестовый сервер всегда останавливается.
"""
import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright
from web_game import WebGame


async def main():
    app = WebGame()
    try:
        port = await app.start('127.0.0.1', 0)
        async with async_playwright() as p:
            cached = sorted((Path.home()/'.cache/ms-playwright').glob('chromium-*/chrome-linux64/chrome'))
            executable = os.environ.get('CHROMIUM_PATH') or (str(cached[-1]) if cached else None)
            browser = await p.chromium.launch(executable_path=executable,
                                             headless=True, chromium_sandbox=True)
            try:
                page = await browser.new_page(viewport={'width': 1440, 'height': 1080})
                errors, external_requests = [], []
                # Нет доступа к внешним ресурсам: разрешён только наш сервер.
                async def local_only(route):
                    if route.request.url.startswith(f'http://127.0.0.1:{port}/'):
                        await route.continue_()
                    else:
                        external_requests.append(route.request.url)
                        await route.abort()
                await page.route('**/*', local_only)
                # Воспроизводим отсутствие новых API в корпоративном браузере.
                await page.add_init_script('''
                    CanvasRenderingContext2D.prototype.roundRect = undefined;
                    AbortSignal.timeout = undefined;
                ''')
                page.on('pageerror', lambda e: errors.append(str(e)))
                await page.goto(f'http://127.0.0.1:{port}')
                assert await page.locator('#settings-drawer').is_hidden()
                await page.get_by_role('button', name='☰ Меню', exact=True).click()
                assert await page.locator('#settings-drawer').is_visible()
                await page.keyboard.press('Escape')
                assert await page.locator('#settings-drawer').is_hidden()
                await page.get_by_role('button', name='☰ Меню', exact=True).click()
                await page.mouse.click(10, 150)
                assert await page.locator('#settings-drawer').is_hidden()
                await page.wait_for_function('() => document.querySelector("#menu-open").getAttribute("aria-expanded") === "false"')
                arena = await page.locator('#arena').bounding_box()
                assert arena['width'] > 1300, arena
                assert arena['y'] + arena['height'] <= 1080, arena
                await page.get_by_role('button', name='Войти в игру').click()
                await page.wait_for_function('() => state?.players.length === 4 && renderedPlayers.length === 4')
                await page.wait_for_function('() => state.players.filter(p=>p.bot).length === 3')
                pid = await page.evaluate('() => world.id')
                human = app.game.players[pid]
                # Контролируемая расстановка для воспроизводимой проверки оружия.
                human.x, human.y = 60, 60
                for i, bot in enumerate(p for p in app.game.players.values() if p.bot):
                    bot.x, bot.y = 900, 400+i*70
                start = human.x
                await page.keyboard.down('d')
                await page.wait_for_function('(x) => state.players.find(p=>p.id===world.id).x>x+5', arg=start)
                await page.keyboard.up('d')
                await page.keyboard.press('2')
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).weapon === "rifle"')
                await page.mouse.move(400, 800)
                await page.keyboard.down(' ')
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).ammo < 30')
                await page.keyboard.up(' ')
                # Малый боезапас приходит с сервера, HUD остаётся на самом поле.
                human.ammo = 3
                await page.wait_for_function('() => document.querySelector("#combat-hud").classList.contains("low") && document.querySelector("#hud-ammo").textContent === "3"')
                assert 'МАЛО ПАТРОНОВ' in await page.locator('#hud-status').inner_text()
                await page.screenshot(path='/tmp/contour-low-ammo.png')
                await page.keyboard.press('r')
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).reloading > 0')
                assert await page.locator('#hud-reload').is_visible()
                assert 'Перезарядка' in await page.locator('#hud-status').inner_text()
                initial = await page.locator('#hud-reload').evaluate('(bar) => bar.value')
                await page.wait_for_function('(v) => document.querySelector("#hud-reload").value > v + .15', arg=initial)
                await page.screenshot(path='/tmp/contour-reload-hud.png')
                await page.wait_for_function('() => {const p=state.players.find(p=>p.id===world.id);return p.reloading===0 && p.ammo===30}')
                assert await page.locator('#hud-ammo').inner_text() == '30'
                assert await page.locator('#hud-reload').is_hidden()
                assert not await page.locator('#combat-hud').evaluate('(hud) => hud.classList.contains("low")')
                await page.keyboard.down('d')
                await page.get_by_role('button', name='☰ Меню', exact=True).click()
                assert await page.get_by_role('button', name='☰ Меню', exact=True).get_attribute('aria-expanded') == 'true'
                assert await page.evaluate('() => keys.size === 0 && !firing')
                await page.keyboard.up('d')
                await page.keyboard.press('2')
                assert await page.evaluate('() => selectedWeapon === "rifle"')
                await page.locator('[data-bot-count="0"]').click()
                await page.wait_for_function('() => state.active_bots === 0')
                await page.locator('[data-bot-count="3"]').click()
                await page.wait_for_function('() => state.active_bots === 3')
                await page.get_by_role('button', name='3 · Дробовик', exact=True).click()
                await page.get_by_role('button', name='Закрыть меню', exact=True).click()
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).weapon === "shotgun"')
                await page.keyboard.down(' ')
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).ammo === 5')
                await page.keyboard.up(' ')
                await page.keyboard.press('1')
                await page.wait_for_function('() => state.players.find(p=>p.id===world.id).weapon === "pistol"')
                second = await browser.new_page()
                second.on('pageerror', lambda e: errors.append(str(e)))
                await second.goto(f'http://127.0.0.1:{port}')
                await second.get_by_role('button', name='Войти в игру').click()
                await page.wait_for_function('() => state.players.length === 5')
                await second.get_by_role('button', name='Выйти', exact=True).click()
                await page.wait_for_function('() => state.players.length === 4')
                await second.close()
                await page.screenshot(path='web_game_running.png')
                # Настраиваем десятый фраг, но попадание, завершение и реванш
                # выполняются настоящим серверным кодом, не подменой DOM.
                human.x, human.y, human.hp, human.frags = 60, 60, 100, 9
                victim = next(p for p in app.game.players.values() if p.bot)
                victim.x, victim.y, victim.hp = 100, 60, 25
                app.game.bullets = [dict(x=70, y=60, vx=800, vy=0, owner=pid, damage=25)]
                await page.wait_for_function('() => state.match.finished')
                await page.get_by_role('button', name='☰ Меню', exact=True).click()
                assert await page.get_by_role('button', name='Реванш', exact=True).is_visible()
                assert 'Победитель' in await page.locator('#match-status').inner_text()
                await page.screenshot(path='/tmp/contour-match-finished.png')
                match_id = app.game.match_id
                await page.get_by_role('button', name='Реванш', exact=True).click()
                await page.wait_for_function('(id) => !state.match.finished && state.match.id>id', arg=match_id)
                assert all(p.frags == 0 for p in app.game.players.values())
                await page.screenshot(path='/tmp/contour-drawer.png')
                await page.get_by_role('button', name='Закрыть меню', exact=True).click()
                await page.set_viewport_size({'width': 390, 'height': 844})
                assert await page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
                await page.get_by_role('button', name='☰ Меню', exact=True).click()
                assert await page.locator('#settings-drawer').is_visible()
                assert await page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
                await page.get_by_role('button', name='Закрыть меню', exact=True).click()
                await page.screenshot(path='/tmp/contour-combat-mobile.png', full_page=True)
                await page.get_by_role('button', name='Выйти', exact=True).click()
                await page.wait_for_function('() => state === null && renderedPlayers.length === 0')
                assert await page.locator('#combat-hud').is_hidden()
                assert await page.locator('#render-error').is_hidden()
                assert not external_requests, external_requests
                assert not errors, errors
                print('PASS: локальные ресурсы без внешних запросов, совместимость Canvas, большое поле, боковое меню (Escape, фон, сброс ввода), выбор 0–3 ботов, HUD патронов и перезарядки, два клиента, оружие, победа, реванш, мобильная вёрстка; ошибок JS нет.')
            finally:
                await browser.close()
    finally:
        await app.stop()


if __name__ == '__main__':
    asyncio.run(main())
