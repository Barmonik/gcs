# %% Ячейка 1 — Импорты и константы
"""Авторитетное ядро веб-арены; notebook сохраняет исходный упрощённый режим."""
import asyncio
import contextlib
import html
import io
import json
import math
import random
import struct
import time
from dataclasses import dataclass, field


PORT = 5555
WIDTH, HEIGHT = 1000, 650
TICK_RATE, RENDER_FPS = 25, 12
PLAYER_RADIUS, BULLET_RADIUS = 14, 3
PLAYER_SPEED, BULLET_SPEED = 180.0, 680.0
DAMAGE, MAX_HP = 25, 100
SHOT_COOLDOWN, RESPAWN_TIME = 0.3, 3.0
MAX_PLAYERS = 8
INPUT_TIMEOUT = 0.6
MAX_PACKET = 64 * 1024
WRITE_TIMEOUT, READ_TIMEOUT = 2.0, 10.0
WALLS = [(200, 130, 65, 230), (440, 70, 150, 60),
         (440, 280, 120, 100), (710, 260, 65, 250),
         (280, 490, 240, 55)]


WEAPONS = {
    'pistol': dict(name='Пистолет', damage=25, cooldown=.32, pellets=1,
                   spread=0, magazine=12, reload=1.15, speed=740, lifetime=1.5),
    'rifle': dict(name='Автомат', damage=17, cooldown=.11, pellets=1,
                  spread=3.5, magazine=30, reload=1.8, speed=800, lifetime=1.3),
    'shotgun': dict(name='Дробовик', damage=18, cooldown=.8, pellets=6,
                    spread=12, magazine=6, reload=2.0, speed=650, lifetime=.42),
}
FRAG_LIMIT = 10


# %% Ячейка 2 — Протокол и геометрия
async def read_message(reader):
    """4 байта big-endian длины + UTF-8 JSON. Ограничение до выделения памяти."""
    header = await asyncio.wait_for(reader.readexactly(4), READ_TIMEOUT)
    size = struct.unpack('!I', header)[0]
    if not 0 < size <= MAX_PACKET:
        raise ValueError('Недопустимый размер сообщения')
    data = await asyncio.wait_for(reader.readexactly(size), READ_TIMEOUT)
    msg = json.loads(data.decode('utf-8'))
    if not isinstance(msg, dict):
        raise ValueError('Ожидается JSON-объект')
    return msg


def pack_message(message):
    payload = json.dumps(message, ensure_ascii=False, allow_nan=False,
                         separators=(',', ':')).encode('utf-8')
    if len(payload) > MAX_PACKET:
        raise ValueError('Слишком большое сообщение')
    return struct.pack('!I', len(payload)) + payload


async def send_message(writer, message):
    writer.write(pack_message(message))
    await asyncio.wait_for(writer.drain(), WRITE_TIMEOUT)


async def close_writer(writer):
    writer.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), WRITE_TIMEOUT)


def circle_rect(x, y, radius, rect):
    rx, ry, rw, rh = rect
    qx, qy = max(rx, min(x, rx + rw)), max(ry, min(y, ry + rh))
    return (x - qx)**2 + (y - qy)**2 <= radius**2


def free_position(x, y, radius=PLAYER_RADIUS):
    return (radius <= x <= WIDTH - radius and radius <= y <= HEIGHT - radius
            and not any(circle_rect(x, y, radius, wall) for wall in WALLS))


def segment_rect(ax, ay, bx, by, rect):
    """Первое пересечение отрезка с AABB, t в [0, 1], либо None."""
    x, y, w, h = rect
    lo, hi = 0.0, 1.0
    for origin, delta, low, high in ((ax, bx-ax, x, x+w),
                                   (ay, by-ay, y, y+h)):
        if abs(delta) < 1e-12:
            if not low <= origin <= high:
                return None
        else:
            a, b = (low-origin)/delta, (high-origin)/delta
            lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
            if lo > hi:
                return None
    return lo


def segment_circle(ax, ay, bx, by, cx, cy, radius):
    dx, dy, fx, fy = bx-ax, by-ay, ax-cx, ay-cy
    c = fx*fx + fy*fy - radius*radius
    if c <= 0:
        return 0.0
    a = dx*dx + dy*dy
    if a <= 1e-12:
        return None
    b = 2*(fx*dx + fy*dy)
    disc = b*b - 4*a*c
    if disc < 0:
        return None
    t = (-b - math.sqrt(disc))/(2*a)
    return t if 0 <= t <= 1 else None


def validate_input(msg):
    if msg.get('type') != 'input':
        raise ValueError('Клиент может отправлять только input')
    result = {}
    for field in ('dx', 'dy', 'angle'):
        value = msg.get(field, 0)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('Направление и угол должны быть конечными числами')
        result[field] = float(value)
    if abs(result['dx']) > 1 or abs(result['dy']) > 1:
        raise ValueError('Направление вне диапазона [-1, 1]')
    for field in ('shoot', 'fire'):
        if type(msg.get(field, False)) is not bool:
            raise ValueError('Ожидается bool')
        result[field] = msg.get(field, False)
    weapon = msg.get('weapon')
    if weapon is not None and (not isinstance(weapon, str) or weapon not in WEAPONS):
        raise ValueError('Неизвестное оружие')
    if type(msg.get('reload', False)) is not bool:
        raise ValueError('Ожидается bool для reload')
    result['weapon'] = weapon
    result['reload'] = msg.get('reload', False)
    result['angle'] %= 360
    return result


# %% Ячейка 3 — Авторитетный сервер
@dataclass
class Player:
    id: int
    x: float
    y: float
    hp: int = MAX_HP
    frags: int = 0
    angle: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    fire: bool = False
    pending_shot: bool = False
    last_input: float = 0.0
    next_shot: float = 0.0
    respawn_at: float = 0.0
    bot: bool = False
    weapon: str = 'pistol'
    ammo: int = 12
    reload_at: float = 0.0
    reload_requested: bool = False
    requested_weapon: str | None = None
    inventory: dict = field(default_factory=lambda: {key: spec['magazine'] for key, spec in WEAPONS.items()})


class ArenaServer:
    def __init__(self, bot_count=0):
        self.players, self.peers, self.bullets = {}, {}, []
        self.next_id = 1
        self.listener = None
        self.tick_task = None
        self.handlers = set()
        self.stopping = False
        self.tick = 0
        self.bot_count = max(0, min(3, bot_count))
        self.bot_controller = None
        self.match_id = 1
        self.winner = None
        self.events = []
        self.event_id = 0
        self.had_humans = False

    def spawn(self):
        # Не появляться внутри стены или другого живого игрока.
        for _ in range(3000):
            x = random.uniform(PLAYER_RADIUS, WIDTH-PLAYER_RADIUS)
            y = random.uniform(PLAYER_RADIUS, HEIGHT-PLAYER_RADIUS)
            if free_position(x, y) and all(
                p.hp <= 0 or math.hypot(x-p.x, y-p.y) > 2*PLAYER_RADIUS + 8
                for p in self.players.values()
            ):
                return x, y
        raise RuntimeError('Не найдена свободная точка появления')

    async def start(self, host, port):
        self.listener = await asyncio.start_server(self.accept, host, port)
        self.tick_task = asyncio.create_task(self.game_loop())
        addresses = ', '.join(str(s.getsockname()) for s in self.listener.sockets)
        print(f'Сервер слушает {addresses}')
        return self

    async def accept(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        pid, sender = None, None
        try:
            # Люди занимают слоты ботов, но общий лимит остаётся восемь.
            if len(self.players) >= MAX_PLAYERS:
                bot = next((p for p in self.players.values() if p.bot), None)
                if bot:
                    self.remove_bot(bot.id)
            if self.stopping or len(self.players) >= MAX_PLAYERS:
                await send_message(writer, {'type': 'error', 'message': 'Сервер полон или остановлен'})
                return
            pid = self.next_id
            self.next_id += 1
            x, y = self.spawn()
            self.players[pid] = Player(pid, x, y, last_input=time.monotonic())
            # У каждого клиента своя очередь на ОДНО последнее состояние.
            # Медленный клиент не блокирует сервер и не накапливает снимки.
            queue = asyncio.Queue(maxsize=1)
            self.peers[pid] = (writer, queue)
            await send_message(writer, {
                'type': 'welcome', 'id': pid, 'width': WIDTH, 'height': HEIGHT,
                'walls': WALLS, 'player_radius': PLAYER_RADIUS,
                'bullet_radius': BULLET_RADIUS, 'weapons': WEAPONS,
            })
            sender = asyncio.create_task(self.send_states(writer, queue))
            print(f'Подключился игрок {pid}')
            # Ограничение частоты чтения: максимум 50 input в секунду.
            while not self.stopping:
                msg = validate_input(await read_message(reader))
                p = self.players.get(pid)
                if p is None:
                    break
                p.dx, p.dy, p.angle = msg['dx'], msg['dy'], msg['angle']
                p.fire = msg['fire']
                p.pending_shot = p.pending_shot or msg['shoot']
                p.requested_weapon = msg['weapon']
                p.reload_requested = p.reload_requested or msg['reload']
                p.last_input = time.monotonic()
                await asyncio.sleep(1/50)
        except (OSError, ValueError, UnicodeError, asyncio.IncompleteReadError,
                asyncio.TimeoutError) as exc:
            if pid is not None and not self.stopping:
                print(f'Соединение {pid} закрыто: {type(exc).__name__}')
        finally:
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            self.peers.pop(pid, None)
            if self.players.pop(pid, None) is not None:
                self.bullets = [b for b in self.bullets if b['owner'] != pid]
                print(f'Отключился игрок {pid}')
            await close_writer(writer)
            self.handlers.discard(task)

    async def send_states(self, writer, queue):
        try:
            while True:
                writer.write(await queue.get())
                await asyncio.wait_for(writer.drain(), WRITE_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            writer.close()  # Читающая задача тоже завершится и удалит игрока.

    def move(self, p, dt):
        # Малые подшаги + скольжение по стене, без туннелирования.
        norm = max(1.0, math.hypot(p.dx, p.dy))
        dx, dy = p.dx/norm*PLAYER_SPEED*dt, p.dy/norm*PLAYER_SPEED*dt
        steps = max(1, math.ceil(max(abs(dx), abs(dy))/(PLAYER_RADIUS/2)))
        for _ in range(steps):
            if free_position(p.x + dx/steps, p.y):
                p.x += dx/steps
            if free_position(p.x, p.y + dy/steps):
                p.y += dy/steps

    def remove_bot(self, pid):
        self.players.pop(pid, None)
        self.bullets = [b for b in self.bullets if b['owner'] != pid]
        if self.bot_controller:
            self.bot_controller.routes.pop(pid, None)
            self.bot_controller.decisions.pop(pid, None)

    def balance_bots(self, now):
        humans = [p for p in self.players.values() if not p.bot]
        bots = [p for p in self.players.values() if p.bot]
        wanted = min(self.bot_count, MAX_PLAYERS-len(humans)) if humans else 0
        for bot in bots[wanted:]:
            self.remove_bot(bot.id)
        if not humans:
            if self.had_humans:
                self.restart_match()
            self.had_humans = False
            return
        self.had_humans = True
        if wanted and self.bot_controller is None:
            from bots import BotController
            self.bot_controller = BotController()
        for _ in range(max(0, wanted-len(bots))):
            pid = self.next_id
            self.next_id += 1
            x, y = self.spawn()
            weapon = list(WEAPONS)[pid % 3]
            self.players[pid] = Player(pid, x, y, bot=True, weapon=weapon,
                ammo=WEAPONS[weapon]['magazine'], last_input=now)

    def restart_match(self):
        # Вызывается только сервером; повторный запрос во время игры ничего не делает.
        self.match_id += 1
        self.winner = None
        self.bullets.clear()
        self.events.clear()
        for p in self.players.values():
            p.hp = MAX_HP
            p.frags = 0
            p.dx = p.dy = 0
            p.fire = p.pending_shot = p.reload_requested = False
            p.reload_at = p.next_shot = p.respawn_at = 0
            p.ammo = WEAPONS[p.weapon]['magazine']
            p.inventory = {key: spec['magazine'] for key, spec in WEAPONS.items()}
            p.requested_weapon = None
            p.x, p.y = self.spawn()
        if self.bot_controller:
            self.bot_controller.routes.clear()
            self.bot_controller.decisions.clear()

    def step(self, dt, now):
        self.balance_bots(now)
        if self.winner is not None:
            self.tick += 1
            return
        for p in self.players.values():
            if p.bot:
                self.bot_controller.update(p, list(self.players.values()), now)
        for p in list(self.players.values()):
            if p.hp <= 0:
                p.pending_shot = False
                if now >= p.respawn_at:
                    p.x, p.y = self.spawn()
                    p.hp, p.next_shot = MAX_HP, now + SHOT_COOLDOWN
                    p.ammo = WEAPONS[p.weapon]['magazine']
                    p.inventory = {key: spec['magazine'] for key, spec in WEAPONS.items()}
                    p.reload_at = 0
                    p.reload_requested = False
                continue
            if now - p.last_input > INPUT_TIMEOUT:
                p.dx = p.dy = 0.0
                p.fire = p.pending_shot = False
            self.move(p, dt)
            # Смена оружия не пополняет магазин: старый боезапас хранится сервером.
            if p.requested_weapon and p.requested_weapon != p.weapon:
                p.inventory[p.weapon] = p.ammo
                p.weapon = p.requested_weapon
                p.ammo = p.inventory[p.weapon]
                p.reload_at = 0
                p.next_shot = max(p.next_shot, now+.25)
            p.requested_weapon = None
            weapon = WEAPONS[p.weapon]
            if p.reload_at and now >= p.reload_at:
                p.ammo = weapon['magazine']
                p.reload_at = 0
            if p.reload_requested and not p.reload_at and p.ammo < weapon['magazine']:
                p.reload_at = now + weapon['reload']
            p.reload_requested = False
            want_shot = p.fire or p.pending_shot
            p.pending_shot = False
            if want_shot and now >= p.next_shot and not p.reload_at and p.ammo > 0:
                p.next_shot = now + weapon['cooldown']
                p.ammo -= 1
                for pellet in range(weapon['pellets']):
                    offset = random.uniform(-weapon['spread'], weapon['spread'])
                    if weapon['pellets'] > 1:
                        offset = -weapon['spread'] + 2*weapon['spread']*pellet/(weapon['pellets']-1)
                    a = math.radians(p.angle + offset)
                    self.bullets.append(dict(x=p.x, y=p.y,
                        vx=math.cos(a)*weapon['speed'], vy=math.sin(a)*weapon['speed'],
                        owner=p.id, damage=weapon['damage'], weapon=p.weapon,
                        expires=now+weapon['lifetime']))
        survivors = []
        for b in self.bullets:
            if now >= b.get('expires', float('inf')):
                continue
            ax, ay = b['x'], b['y']
            bx, by = ax+b['vx']*dt, ay+b['vy']*dt
            # Ищем САМОЕ РАННЕЕ столкновение, стены выигрывают при равенстве.
            hit_t, victim = 2.0, None
            r = BULLET_RADIUS
            for x, y, w, h in WALLS:
                t = segment_rect(ax, ay, bx, by, (x-r, y-r, w+2*r, h+2*r))
                if t is not None and t < hit_t:
                    hit_t, victim = t, None
            for p in self.players.values():
                if p.id == b['owner'] or p.hp <= 0:
                    continue
                t = segment_circle(ax, ay, bx, by, p.x, p.y, PLAYER_RADIUS+r)
                if t is not None and t < hit_t:
                    hit_t, victim = t, p
            if hit_t <= 1:
                if victim:
                    victim.hp = max(0, victim.hp-b.get('damage', DAMAGE))
                    if victim.hp == 0:
                        victim.respawn_at = now + RESPAWN_TIME
                        victim.dx = victim.dy = 0.0
                        victim.fire = victim.pending_shot = False
                        killer = self.players.get(b['owner'])
                        if killer:
                            killer.frags += 1
                        self.event_id += 1
                        self.events.append(dict(id=self.event_id, killer=b['owner'],
                            victim=victim.id, weapon=b.get('weapon', 'pistol')))
                        self.events = self.events[-6:]
                        if killer and killer.frags >= FRAG_LIMIT:
                            self.winner = killer.id
                            self.bullets = []
                            self.tick += 1
                            return
                        print(f'Убийство: {b["owner"]} → {victim.id}')
                continue
            if r <= bx <= WIDTH-r and r <= by <= HEIGHT-r:
                b['x'], b['y'] = bx, by
                survivors.append(b)
        self.bullets = survivors
        self.tick += 1

    def snapshot(self, now):
        return {'type': 'state', 'tick': self.tick, 'players': [
            dict(id=p.id, x=p.x, y=p.y, hp=p.hp, frags=p.frags, angle=p.angle,
                 bot=p.bot, weapon=p.weapon, ammo=p.ammo,
                 magazine=WEAPONS[p.weapon]['magazine'],
                 reloading=max(0, p.reload_at-now),
                 respawn=max(0, p.respawn_at-now) if p.hp <= 0 else 0)
            for p in self.players.values()],
            'bullets': [dict(x=b['x'], y=b['y'], owner=b['owner']) for b in self.bullets],
            'match': dict(id=self.match_id, limit=FRAG_LIMIT, winner=self.winner,
                          finished=self.winner is not None),
            'bot_count': self.bot_count,
            'active_bots': sum(p.bot for p in self.players.values()),
            'events': list(self.events)}

    async def game_loop(self):
        try:
            while True:
                started = time.monotonic()
                # Фиксированный шаг: после задержки не происходит скачка сквозь стены.
                self.step(1/TICK_RATE, started)
                packet = pack_message(self.snapshot(started))
                for _, queue in list(self.peers.values()):
                    if queue.full():
                        queue.get_nowait()
                    queue.put_nowait(packet)
                await asyncio.sleep(max(0, 1/TICK_RATE-(time.monotonic()-started)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f'Ошибка игрового цикла: {exc!r}; остановите сервер через await server.stop()')
            raise

    async def stop(self):
        self.stopping = True
        if self.listener:
            self.listener.close()
            await self.listener.wait_closed()
        if self.tick_task:
            self.tick_task.cancel()
            await asyncio.gather(self.tick_task, return_exceptions=True)
        for writer, _ in list(self.peers.values()):
            writer.close()
        tasks = list(self.handlers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        print('Сервер остановлен')


