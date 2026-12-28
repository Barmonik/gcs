"""python3 -m unittest -v test_arena.py

Сетевые/геометрические тесты не требуют Jupyter и matplotlib: AST-загрузчик
исключает ТОЛЬКО импорты UI-библиотек. Игровой код выполняется без изменений.
Это не тест отображения виджетов в браузере.
"""
import ast
import asyncio
import contextlib
import importlib.util
import io
import json
import math
from pathlib import Path
import struct
import sys
import time
import types
import unittest


def load_core():
    path = Path(__file__).with_name('arena.py')
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    excluded = ('matplotlib', 'ipywidgets', 'IPython')
    tree.body = [node for node in tree.body if not (
        isinstance(node, ast.Import) and any(a.name.startswith(excluded) for a in node.names)
        or isinstance(node, ast.ImportFrom) and node.module.startswith(excluded))]
    module = types.ModuleType('arena_headless')
    sys.modules[module.__name__] = module
    exec(compile(tree, str(path), 'exec'), module.__dict__)
    return module


a = load_core()


class GeometryTests(unittest.TestCase):
    def test_position_and_wall(self):
        self.assertTrue(a.free_position(50, 50))
        self.assertFalse(a.free_position(0, 50))
        self.assertFalse(a.free_position(195, 140))

    def test_segment_geometry(self):
        self.assertAlmostEqual(a.segment_rect(0, 5, 100, 5, (40, 0, 10, 10)), .4)
        self.assertIsNone(a.segment_rect(0, 20, 100, 20, (40, 0, 10, 10)))
        self.assertAlmostEqual(a.segment_circle(0, 0, 100, 0, 50, 0, 10), .4)
        self.assertIsNone(a.segment_circle(0, 30, 100, 30, 50, 0, 10))

    def test_input_validation(self):
        for change in ({'dx': float('nan')}, {'dy': 2}, {'angle': float('inf')},
                       {'dx': True}, {'shoot': 'yes'}, {'type': 'state'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                a.validate_input(dict(dict(type='input'), **change))
        self.assertEqual(a.validate_input(dict(type='input', angle=-90))['angle'], 270)

    def test_diagonal_speed_and_wall(self):
        server = a.ArenaServer()
        p = a.Player(1, 50, 50, dx=1, dy=1)
        server.move(p, .1)
        self.assertAlmostEqual(math.hypot(p.x-50, p.y-50), a.PLAYER_SPEED*.1)
        p.x, p.y, p.dx, p.dy = 180, 180, 1, 0
        server.move(p, 1)
        self.assertLess(p.x, 200-a.PLAYER_RADIUS)
        self.assertTrue(a.free_position(p.x, p.y))

    def test_damage_kill_respawn_cooldown(self):
        server = a.ArenaServer()
        now = time.monotonic()
        shooter = a.Player(1, 60, 60, fire=True, last_input=now)
        target = a.Player(2, 125, 60, last_input=now)
        server.players = {1: shooter, 2: target}
        with contextlib.redirect_stdout(io.StringIO()):
            for i in range(4):
                t = now+i*.31
                shooter.last_input = target.last_input = t
                server.step(.1, t)
        self.assertEqual(target.hp, 0)
        self.assertEqual(shooter.frags, 1)
        shooter.fire = False
        server.step(.04, t+2.9)
        self.assertEqual(target.hp, 0)
        server.step(.04, t+3.01)
        self.assertEqual(target.hp, 100)
        self.assertTrue(a.free_position(target.x, target.y))
        shooter.pending_shot = True
        shooter.last_input = t+3.02
        shooter.next_shot = t+10
        server.step(.04, t+3.02)
        self.assertEqual(len(server.bullets), 0)

    def test_wall_stops_bullet_before_player(self):
        server = a.ArenaServer()
        now = time.monotonic()
        server.players = {1: a.Player(1, 160, 200), 2: a.Player(2, 300, 200)}
        server.bullets = [dict(x=160, y=200, vx=1000, vy=0, owner=1)]
        server.step(.2, now)
        self.assertEqual(server.players[2].hp, 100)
        self.assertEqual(server.bullets, [])

    def test_input_watchdog(self):
        server = a.ArenaServer()
        now = time.monotonic()
        p = a.Player(1, 50, 50, dx=1, fire=True, pending_shot=True,
                     last_input=now-a.INPUT_TIMEOUT-.1)
        server.players[1] = p
        server.step(.04, now)
        self.assertEqual(p.x, 50)
        self.assertFalse(p.fire)
        self.assertEqual(server.bullets, [])


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_packet(self):
        reader = asyncio.StreamReader()
        packet = a.pack_message({'type': 'test', 'text': 'Привет'})
        async def feed():
            for byte in packet:
                reader.feed_data(bytes([byte]))
                await asyncio.sleep(0)
        feeder = asyncio.create_task(feed())
        self.assertEqual((await a.read_message(reader))['text'], 'Привет')
        await feeder

    async def test_oversize_and_wrong_shape(self):
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack('!I', a.MAX_PACKET+1))
        with self.assertRaises(ValueError):
            await a.read_message(reader)
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack('!I', 2)+b'[]')
        with self.assertRaises(ValueError):
            await a.read_message(reader)


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = await a.start_server('127.0.0.1', 0)
        self.port = self.server.listener.sockets[0].getsockname()[1]
        self.clients = []
        self.raw = []

    async def asyncTearDown(self):
        for client in self.clients:
            await client.stop()
        for writer in self.raw:
            await a.close_writer(writer)
        await self.server.stop()

    async def client(self):
        client = await a.ArenaClient().connect('127.0.0.1', self.port, show=False)
        self.clients.append(client)
        return client

    async def wait_for(self, predicate):
        async def wait():
            while not predicate():
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait(), 3)

    async def test_two_real_clients_movement_and_disconnect(self):
        first, second = await self.client(), await self.client()
        await self.wait_for(lambda: first.state and second.state and
                            len(first.state['players']) == 2)
        self.assertNotEqual(first.id, second.id)
        self.server.players[first.id].x = self.server.players[first.id].y = 50
        first.direction = (1, 0)
        await self.wait_for(lambda: self.server.players[first.id].x > 60)
        first.direction = (0, 0)
        await second.stop()
        await self.wait_for(lambda: first.state and len(first.state['players']) == 1)

    async def test_eight_players_and_ninth_rejected(self):
        for _ in range(8):
            await self.client()
        with self.assertRaisesRegex(ConnectionError, 'полон'):
            await a.ArenaClient().connect('127.0.0.1', self.port, show=False)
        self.assertEqual(len(self.server.players), 8)

    async def test_invalid_input_disconnects_only_sender(self):
        good = await self.client()
        reader, writer = await asyncio.open_connection('127.0.0.1', self.port)
        self.raw.append(writer)
        bad = await a.read_message(reader)
        await a.send_message(writer, {'type': 'input', 'dx': 900})
        await self.wait_for(lambda: bad['id'] not in self.server.players)
        await self.wait_for(lambda: good.state and len(good.state['players']) == 1)
        self.assertFalse(self.server.tick_task.done())

    async def test_shooting_kill_and_respawn_over_tcp(self):
        first, second = await self.client(), await self.client()
        shooter = self.server.players[first.id]
        target = self.server.players[second.id]
        shooter.x, shooter.y = 60, 60
        target.x, target.y = 125, 60
        for expected_hp in (75, 50, 25, 0):
            first.request_shot()
            await self.wait_for(lambda: target.hp == expected_hp)
            await asyncio.sleep(.32)
        self.assertEqual(shooter.frags, 1)
        await self.wait_for(lambda: target.hp == 100)
        await self.wait_for(lambda: second.state and any(
            p['id'] == second.id and p['hp'] == 100 for p in second.state['players']))

    async def test_state_queue_is_bounded(self):
        await self.client()
        await asyncio.sleep(.15)
        for _, queue in self.server.peers.values():
            self.assertEqual(queue.maxsize, 1)
            self.assertLessEqual(queue.qsize(), 1)


class NotebookTests(unittest.TestCase):
    def test_six_valid_cells_match_source(self):
        path = Path(__file__).with_name('network_arena.ipynb')
        nb = json.loads(path.read_text(encoding='utf-8'))
        cells = [cell for cell in nb['cells'] if cell['cell_type'] == 'code']
        self.assertEqual(len(cells), 6)
        source = ''.join(''.join(cell['source']) for cell in cells)
        self.assertEqual(source, Path(__file__).with_name('arena.py').read_text(encoding='utf-8'))
        for cell in cells:
            compile(''.join(cell['source']), '<cell>', 'exec')


if __name__ == '__main__':
    unittest.main(verbosity=2)
