# %% Ячейка 1 — Импорты и константы
"""Сетевая арена: исходник тех же шести ячеек, что и в notebook."""
import asyncio
import contextlib
import html
import io
import json
import math
import random
import struct
import time
from dataclasses import dataclass

import matplotlib.pyplot as plt
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Rectangle
import ipywidgets as widgets
from IPython.display import Image, display, update_display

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


class ArenaServer:
    def __init__(self):
        self.players, self.peers, self.bullets = {}, {}, []
        self.next_id = 1
        self.listener = None
        self.tick_task = None
        self.handlers = set()
        self.stopping = False
        self.tick = 0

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
                'bullet_radius': BULLET_RADIUS,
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

    def step(self, dt, now):
        for p in list(self.players.values()):
            if p.hp <= 0:
                p.pending_shot = False
                if now >= p.respawn_at:
                    p.x, p.y = self.spawn()
                    p.hp, p.next_shot = MAX_HP, now + SHOT_COOLDOWN
                continue
            if now - p.last_input > INPUT_TIMEOUT:
                p.dx = p.dy = 0.0
                p.fire = p.pending_shot = False
            self.move(p, dt)
            want_shot = p.fire or p.pending_shot
            p.pending_shot = False  # Клик во время кулдауна не ставится в очередь.
            if want_shot and now >= p.next_shot:
                p.next_shot = now + SHOT_COOLDOWN
                a = math.radians(p.angle)
                self.bullets.append(dict(x=p.x, y=p.y,
                    vx=math.cos(a)*BULLET_SPEED, vy=math.sin(a)*BULLET_SPEED,
                    owner=p.id))
                print(f'Выстрел: игрок {p.id}')
        survivors = []
        for b in self.bullets:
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
                    victim.hp = max(0, victim.hp-DAMAGE)
                    if victim.hp == 0:
                        victim.respawn_at = now + RESPAWN_TIME
                        victim.dx = victim.dy = 0.0
                        victim.fire = victim.pending_shot = False
                        killer = self.players.get(b['owner'])
                        if killer:
                            killer.frags += 1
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
                 respawn=max(0, p.respawn_at-now) if p.hp <= 0 else 0)
            for p in self.players.values()],
            'bullets': [dict(x=b['x'], y=b['y'], owner=b['owner']) for b in self.bullets]}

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


# %% Ячейка 4 — Клиент: ipywidgets и matplotlib
class ArenaClient:
    def __init__(self):
        self.reader = self.writer = None
        self.id = None
        self.state = None
        self.tasks = []
        self.closed = False
        self.direction = (0, 0)
        self.pulse_until = 0.0
        self.shot = False
        self.fig = None
        self.display_id = None
        self.controls = None
        self.status = None
        self.actors = {}
        self.background = None

    async def connect(self, host, port, show=True):
        try:
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), 5)
            welcome = await read_message(self.reader)
            if welcome.get('type') != 'welcome':
                raise ConnectionError(welcome.get('message', 'Нет приветствия сервера'))
            self.id = welcome['id']
            self.world = welcome
            if show:
                self.build_ui()
            self.tasks = [asyncio.create_task(self.receive_loop()),
                          asyncio.create_task(self.input_loop())]
            if show:
                self.tasks.append(asyncio.create_task(self.render_loop()))
            return self
        except BaseException:
            if self.writer:
                await close_writer(self.writer)
            self.closed = True
            raise

    def set_direction(self, value):
        self.direction = value
        self.pulse_until = 0.0

    def pulse(self, dx, dy):
        self.move_select.value = (0, 0)
        self.direction = (dx, dy)
        self.pulse_until = time.monotonic() + 0.18

    def request_shot(self, _=None):
        self.shot = True

    def build_ui(self):
        self.angle = widgets.IntSlider(value=0, min=0, max=359, step=1,
            description='Прицел °', continuous_update=True,
            layout=widgets.Layout(width='390px'))
        directions = [('■ Стоп', (0, 0)), ('↑', (0, 1)), ('↗', (1, 1)),
                      ('→', (1, 0)), ('↘', (1, -1)), ('↓', (0, -1)),
                      ('↙', (-1, -1)), ('←', (-1, 0)), ('↖', (-1, 1))]
        self.move_select = widgets.ToggleButtons(options=directions,
            description='Движение:', value=(0, 0))
        self.move_select.observe(lambda c: self.set_direction(c['new']), names='value')
        arrows = []
        for title, dx, dy in [('Шаг ←', -1, 0), ('Шаг ↑', 0, 1),
                               ('Шаг ↓', 0, -1), ('Шаг →', 1, 0)]:
            button = widgets.Button(description=title, layout=widgets.Layout(width='95px'))
            button.on_click(lambda _, dx=dx, dy=dy: self.pulse(dx, dy))
            arrows.append(button)
        shot = widgets.Button(description='Выстрел', button_style='primary')
        shot.on_click(self.request_shot)
        self.auto_fire = widgets.Checkbox(value=False, description='Автоогонь')
        stop = widgets.Button(description='Отключиться')
        stop.on_click(lambda _: asyncio.create_task(self.stop()))
        self.status = widgets.HTML(value=f'<b>Игрок {self.id}</b> — подключён')
        self.controls = widgets.VBox([self.status, self.move_select,
            widgets.HBox(arrows), widgets.HBox([self.angle, shot, self.auto_fire]), stop])
        display(self.controls)
        # Figure без pyplot-менеджера: Jupyter не создаст второй статичный рисунок.
        self.fig = Figure(figsize=(10, 5.7), dpi=85)
        FigureCanvasAgg(self.fig)
        self.ax = self.fig.add_axes([0.025, 0.06, 0.72, 0.86])
        self.side = self.fig.add_axes([0.77, 0.08, 0.22, 0.82])
        self.ax.set(xlim=(0, self.world['width']), ylim=(0, self.world['height']),
                    aspect='equal', title=f'Арена · вы — P{self.id}')
        self.ax.set_facecolor('#f4f4f5')
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        for x, y, w, h in self.world['walls']:
            self.ax.add_patch(Rectangle((x, y), w, h, facecolor='#b4b4bc',
                                       edgecolor='#52525b', hatch='//'))
        self.side.axis('off')
        self.score_text = self.side.text(0, 1, '', va='top', fontsize=10,
                                         fontfamily='DejaVu Sans Mono', color='#18181b')
        self.bullet_artist, = self.ax.plot([], [], 'o', ms=3, color='#18181b')
        handle = display(self.frame(), display_id=True)
        self.display_id = handle.display_id

    def frame(self):
        # Явный PNG работает и без активированного inline-backend Jupyter.
        buffer = io.BytesIO()
        self.fig.savefig(buffer, format='png', dpi=self.fig.dpi)
        return Image(data=buffer.getvalue())

    async def input_loop(self):
        try:
            while not self.closed:
                if self.pulse_until and time.monotonic() >= self.pulse_until:
                    self.set_direction((0, 0))
                dx, dy = self.direction
                # Один пакет раз в 50 мс служит также heartbeat.
                angle = self.angle.value if self.controls else 0
                auto = self.auto_fire.value if self.controls else False
                shot, self.shot = self.shot, False
                await send_message(self.writer, dict(type='input', dx=dx, dy=dy,
                    angle=angle, shoot=shot, fire=auto))
                await asyncio.sleep(0.05)
        except (OSError, asyncio.TimeoutError) as exc:
            await self.stop(f'Ошибка отправки: {type(exc).__name__}')

    async def receive_loop(self):
        try:
            while not self.closed:
                msg = await read_message(self.reader)
                if msg.get('type') == 'state':
                    self.state = msg  # Только последний полный снимок, без prediction.
        except (OSError, ValueError, UnicodeError, asyncio.IncompleteReadError,
                asyncio.TimeoutError) as exc:
            await self.stop(f'Соединение закрыто: {type(exc).__name__}')

    def render(self):
        if not self.state:
            return
        players = self.state['players']
        live_ids = {p['id'] for p in players}
        for pid in set(self.actors) - live_ids:
            for artist in self.actors.pop(pid):
                artist.remove()
        for p in players:
            pid, alive = p['id'], p['hp'] > 0
            if pid not in self.actors:
                # Игроки различаются номерами, а не восемью близкими цветами.
                circle = Circle((p['x'], p['y']), self.world['player_radius'],
                                facecolor='#71717a', edgecolor='#18181b', linewidth=1.5)
                self.ax.add_patch(circle)
                aim, = self.ax.plot([], [], color='#18181b', linewidth=1.5)
                label = self.ax.text(0, 0, f'P{pid}', ha='center', fontsize=9, color='#18181b')
                self.actors[pid] = (circle, aim, label)
            circle, aim, label = self.actors[pid]
            circle.center = (p['x'], p['y'])
            circle.set_facecolor('#075985' if alive and pid == self.id else
                                 ('#e4e4e7' if alive else '#71717a'))
            circle.set_linestyle('-' if alive else '--')
            a = math.radians(p['angle'])
            length = self.world['player_radius'] + 20
            aim.set_data([p['x'], p['x']+math.cos(a)*length],
                         [p['y'], p['y']+math.sin(a)*length])
            aim.set_visible(alive)
            label.set_position((p['x'], p['y']+self.world['player_radius']+7))
        bullets = self.state['bullets']
        self.bullet_artist.set_data([b['x'] for b in bullets], [b['y'] for b in bullets])
        rows = ['ИГРОК ФРАГИ  HP', '---------------']
        for p in sorted(players, key=lambda p: (-p['frags'], p['id'])):
            marker = '*' if p['id'] == self.id else ' '
            rows.append(f'{marker}P{p["id"]:<3} {p["frags"]:>4} {p["hp"]:>4}')
            if p['hp'] <= 0:
                rows.append(f'  Респавн {p["respawn"]:.1f}с')
        rows += ['', '* — вы', '0° →  90° ↑', '180° ← 270° ↓']
        self.score_text.set_text('\n'.join(rows))
        update_display(self.frame(), display_id=self.display_id)

    async def render_loop(self):
        try:
            while not self.closed:
                started = time.monotonic()
                self.render()
                await asyncio.sleep(max(0, 1/RENDER_FPS-(time.monotonic()-started)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.stop(f'Ошибка рендера: {exc!r}')

    async def stop(self, reason='Клиент отключён'):
        if self.closed:
            return
        self.closed = True
        current = asyncio.current_task()
        others = [t for t in self.tasks if t is not current]
        for task in others:
            task.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        if self.writer:
            await close_writer(self.writer)
        if self.status:
            self.status.value = f'<b>{html.escape(reason)}</b>'
        if self.controls:
            # VBox/HBox сами не блокируют вложенные кнопки — обходим рекурсивно.
            def disable(widget):
                if hasattr(widget, 'disabled'):
                    widget.disabled = True
                for child in getattr(widget, 'children', ()):
                    disable(child)
            disable(self.controls)
        if self.fig:
            plt.close(self.fig)
        print(f'Игрок {self.id}: {reason}')


# %% Ячейка 5 — Запуск сервера
async def start_server(host='0.0.0.0', port=PORT):
    """Возвращает сервер; игровой цикл уже работает через create_task.

    ВАЖНО: 0.0.0.0 открывает порт на всех интерфейсах. Только доверенная LAN.
    Для локального теста: host='127.0.0.1', port=0 выбирает свободный порт.
    """
    return await ArenaServer().start(host, port)

# На машине хоста РАСКОММЕНТИРУЙТЕ следующую строку и выполните ячейку:
# server = await start_server()
# Остановка: await server.stop()


# %% Ячейка 6 — Запуск клиента
async def start_client(server_ip='127.0.0.1', port=PORT):
    """Подключиться из уже работающего event loop Jupyter, без asyncio.run()."""
    return await ArenaClient().connect(server_ip, port)

# На каждом компьютере РАСКОММЕНТИРУЙТЕ и выполните:
# client = await start_client('127.0.0.1')  # замените IP для подключения по LAN
# Остановка: await client.stop()
