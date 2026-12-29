"""Проверки расширенного веб-ядра: python3 -m unittest -v test_web_arena.py."""
import asyncio
import random
import time
import unittest

import arena_core as a
from bots import BotController, visible
from web_game import WebGame


class CombatTests(unittest.TestCase):
    def setUp(self):
        random.seed(42)
        self.server = a.ArenaServer()
        self.p = a.Player(1, 60, 60, last_input=10)
        self.server.players[1] = self.p
        self.server.next_id = 2

    def step(self, now=10, dt=.04):
        self.p.last_input = now
        self.server.step(dt, now)

    def test_validation(self):
        for extra in ({'weapon': []}, {'weapon': 'laser'}, {'reload': 1}):
            with self.assertRaises(ValueError):
                a.validate_input({'type': 'input', **extra})
        self.assertEqual(a.validate_input({'type': 'input', 'weapon': 'rifle'})['weapon'], 'rifle')

    def test_magazine_cooldown_and_reload(self):
        self.p.fire = True
        self.p.ammo = 1
        self.step()
        self.assertEqual(self.p.ammo, 0)
        self.assertEqual(len(self.server.bullets), 1)
        self.step(10.4)
        self.assertEqual(self.p.ammo, 0)
        self.p.reload_requested = True
        self.step(10.5)
        self.assertGreater(self.p.reload_at, 10.5)
        self.p.fire = False
        self.step(11.7)
        self.assertEqual(self.p.ammo, 12)
        self.assertEqual(self.p.reload_at, 0)

    def test_switch_preserves_ammo_and_cancels_reload(self):
        self.p.ammo = 3
        self.p.reload_at = 12
        self.p.requested_weapon = 'rifle'
        self.step()
        self.assertEqual((self.p.weapon, self.p.ammo, self.p.reload_at), ('rifle', 30, 0))
        self.p.requested_weapon = 'pistol'
        self.step(10.1)
        self.assertEqual(self.p.ammo, 3)
        self.p.fire = True
        self.step(10.2)
        self.assertEqual(self.p.ammo, 3)  # Задержка смены оружия.

    def test_weapon_pellets_cooldown_and_damage(self):
        for key, spec in a.WEAPONS.items():
            with self.subTest(weapon=key):
                self.server.bullets.clear()
                self.p.weapon, self.p.ammo = key, spec['magazine']
                self.p.next_shot = 0
                self.p.fire = True
                self.step()
                self.assertEqual(len(self.server.bullets), spec['pellets'])
                self.assertTrue(all(b['damage'] == spec['damage'] for b in self.server.bullets))
                self.assertEqual(self.p.ammo, spec['magazine']-1)
                self.step(10.04)
                self.assertEqual(self.p.ammo, spec['magazine']-1)

    def test_short_shotgun_range(self):
        self.p.weapon = 'shotgun'
        self.p.fire = True
        self.step()
        self.p.fire = False
        self.step(10.5)
        self.assertEqual(self.server.bullets, [])

    def test_wall_blocks_damage(self):
        victim = a.Player(2, 300, 180, last_input=10)
        self.server.players[2] = victim
        self.server.bullets = [dict(x=180, y=180, vx=800, vy=0, owner=1, damage=100)]
        self.step(dt=.2)
        self.assertEqual(victim.hp, 100)
        self.assertFalse(self.server.bullets)

    def test_win_freezes_world_and_restart_resets(self):
        self.p.frags = 9
        victim = a.Player(2, 100, 60, hp=25, last_input=10)
        self.server.players[2] = victim
        self.server.bullets = [dict(x=70, y=60, vx=800, vy=0, owner=1, damage=25)]
        self.step()
        self.assertEqual(self.server.winner, 1)
        self.assertEqual(self.p.frags, 10)
        self.assertEqual(self.server.events[-1]['victim'], 2)
        self.p.dx, self.p.fire = 1, True
        x = self.p.x
        self.step(14)
        self.assertEqual(self.p.x, x)
        self.assertEqual(victim.hp, 0)
        self.server.restart_match()
        self.assertIsNone(self.server.winner)
        self.assertEqual(self.server.match_id, 2)
        self.assertFalse(self.server.events)
        for p in self.server.players.values():
            self.assertEqual((p.hp, p.frags, p.reload_at), (100, 0, 0))
            self.assertFalse(p.fire)
            self.assertTrue(a.free_position(p.x, p.y))

    def test_respawn_refills_all_weapons(self):
        self.p.hp, self.p.respawn_at = 0, 10
        self.p.inventory['rifle'] = 0
        self.p.ammo = 0
        self.step()
        self.assertEqual(self.p.hp, 100)
        self.assertEqual(self.p.ammo, 12)
        self.assertEqual(self.p.inventory['rifle'], 30)


class BotTests(unittest.TestCase):
    def test_navigation_avoids_walls(self):
        controller = BotController()
        route = controller.path((150, 200), (310, 200))
        self.assertTrue(route)
        self.assertTrue(all(a.free_position(*p) for p in route))
        self.assertTrue(all(visible(*p, *q, a.PLAYER_RADIUS) for p, q in zip(route, route[1:])))
        bot = a.Player(1, 150, 200, bot=True)
        target = a.Player(2, 310, 200)
        controller.update(bot, [bot, target], 10)
        self.assertFalse(bot.fire)  # Нет стрельбы через стену.
        self.assertGreater(abs(bot.dx)+abs(bot.dy), 0)

    def test_slots_and_cleanup(self):
        server = a.ArenaServer(bot_count=3)
        server.players[1] = a.Player(1, 50, 50)
        server.next_id = 2
        server.step(.04, 10)
        self.assertEqual(sum(p.bot for p in server.players.values()), 3)
        for pid in range(10, 15):
            server.players[pid] = a.Player(pid, 50, 50)
        server.step(.04, 10.04)
        self.assertEqual(len(server.players), 8)
        self.assertEqual(sum(p.bot for p in server.players.values()), 2)
        for pid in [p.id for p in server.players.values() if not p.bot]:
            server.players.pop(pid)
        server.step(.04, 10.08)
        self.assertFalse(server.players)

    def test_bots_move_fight_and_finish_match(self):
        # Воспроизводимая расстановка: лимит времени теста — не правило матча.
        random.seed(42)
        server = a.ArenaServer(bot_count=3)
        server.players[1] = a.Player(1, 50, 50, last_input=10)
        server.next_id = 2
        for tick in range(9000):
            server.step(.04, 10+tick*.04)
            if server.winner is not None:
                break
        self.assertIsNotNone(server.winner)
        self.assertEqual(server.players[server.winner].frags, 10)
        self.assertTrue(all(a.free_position(p.x, p.y) for p in server.players.values()))


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_count_settings(self):
        app = WebGame()
        try:
            await app.start('127.0.0.1', 0)
            headers = {'content-type': 'application/json'}
            status, _, _ = await app.route('POST', '/api/bots', headers, b'{"count":0}')
            self.assertEqual(status, 401)
            _, _, joined = await app.route('POST', '/api/join', headers, b'{}')
            headers['authorization'] = 'Bearer '+joined['token']
            import json
            for count in (0, 1, 2, 3, 0):
                status, _, _ = await app.route('POST', '/api/bots', headers, json.dumps({'count': count}).encode())
                self.assertEqual(status, 200)
                app.game.balance_bots(time.monotonic())
                snapshot = app.game.snapshot(time.monotonic())
                self.assertEqual(snapshot['bot_count'], count)
                self.assertEqual(snapshot['active_bots'], count)
            for count in (-1, 4, True, 1.5, '2', None):
                status, _, _ = await app.route('POST', '/api/bots', headers, json.dumps({'count': count}).encode())
                self.assertEqual(status, 400)
                self.assertEqual(app.game.bot_count, 0)
        finally:
            await app.stop()


    async def test_authorized_restart_and_extended_input(self):
        app = WebGame()
        try:
            await app.start('127.0.0.1', 0)
            headers = {'content-type': 'application/json'}
            status, _, data = await app.route('POST', '/api/join', headers, b'{}')
            self.assertEqual(status, 200)
            self.assertIn('shotgun', data['world']['weapons'])
            status, _, _ = await app.route('POST', '/api/restart', headers, b'{}')
            self.assertEqual(status, 401)
            headers['authorization'] = 'Bearer '+data['token']
            status, _, _ = await app.route('POST', '/api/restart', headers, b'{}')
            self.assertEqual(status, 409)
            app.game.winner = data['world']['id']
            status, _, _ = await app.route('POST', '/api/restart', headers, b'{}')
            self.assertEqual(status, 200)
            self.assertIsNone(app.game.winner)
        finally:
            await app.stop()


if __name__ == '__main__':
    unittest.main()
