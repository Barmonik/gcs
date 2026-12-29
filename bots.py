"""Серверная навигация ботов: сетка свободных точек и поиск пути в ширину."""
import math
import random
from collections import deque

from arena_core import (WIDTH, HEIGHT, PLAYER_RADIUS, WALLS, free_position,
                        segment_rect)


def visible(ax, ay, bx, by, clearance=0):
    return not any(segment_rect(ax, ay, bx, by,
        (x-clearance, y-clearance, w+2*clearance, h+2*clearance)) is not None
        for x, y, w, h in WALLS)


class BotController:
    def __init__(self):
        self.nodes = [(x, y) for x in range(25, WIDTH, 25)
                      for y in range(25, HEIGHT, 25) if free_position(x, y)]
        nodes = set(self.nodes)
        self.graph = {p: [q for q in ((p[0]+25, p[1]), (p[0]-25, p[1]),
                                    (p[0], p[1]+25), (p[0], p[1]-25))
                         if q in nodes and visible(*p, *q, PLAYER_RADIUS)]
                      for p in self.nodes}
        self.routes = {}
        self.decisions = {}

    def nearest(self, x, y):
        candidates = sorted(self.nodes, key=lambda p: (p[0]-x)**2+(p[1]-y)**2)
        return next((p for p in candidates if visible(x, y, *p, PLAYER_RADIUS)), None)

    def path(self, start, end):
        a, b = self.nearest(*start), self.nearest(*end)
        if a is None or b is None:
            return []
        parents, queue = {a: None}, deque([a])
        while queue:
            node = queue.popleft()
            if node == b:
                result = []
                while node is not None:
                    result.append(node)
                    node = parents[node]
                return list(reversed(result))
            for nxt in self.graph[node]:
                if nxt not in parents:
                    parents[nxt] = node
                    queue.append(nxt)
        return []

    def update(self, bot, players, now):
        targets = [p for p in players if p.id != bot.id and p.hp > 0]
        bot.last_input = now
        if not targets or bot.hp <= 0:
            bot.dx = bot.dy = 0
            bot.fire = False
            return
        target = min(targets, key=lambda p: math.hypot(p.x-bot.x, p.y-bot.y))
        distance = math.hypot(target.x-bot.x, target.y-bot.y)
        sight = visible(bot.x, bot.y, target.x, target.y, 3)
        # Реакция и ошибка прицеливания обновляются не каждый тик.
        decision = self.decisions.get(bot.id)
        if decision is None or now >= decision[0] or decision[1] != target.id:
            previous_target = decision[1] if decision else None
            ready = now + .35 if previous_target != target.id else decision[3]
            decision = (now+.22, target.id, random.uniform(-7, 7), ready)
            self.decisions[bot.id] = decision
        bot.angle = math.degrees(math.atan2(target.y-bot.y, target.x-bot.x)) + decision[2]
        bot.fire = sight and distance < 570 and now >= decision[3]
        if bot.ammo == 0:
            bot.reload_requested = True
        preferred = 160 if bot.weapon == 'shotgun' else 300
        if sight and distance < preferred:
            # Небольшой стрейф; коллизии остаются в общем серверном move().
            a = math.atan2(target.y-bot.y, target.x-bot.x) + math.pi/2
            sign = 1 if int(now/2+bot.id) % 2 else -1
            bot.dx, bot.dy = math.cos(a)*sign*.5, math.sin(a)*sign*.5
            return
        if visible(bot.x, bot.y, target.x, target.y, PLAYER_RADIUS):
            waypoint = (target.x, target.y)
        else:
            route = self.routes.get(bot.id)
            if route is None or now >= route[0]:
                route = (now+.7, self.path((bot.x, bot.y), (target.x, target.y)))
                self.routes[bot.id] = route
            path = route[1]
            while path and math.hypot(path[0][0]-bot.x, path[0][1]-bot.y)<9:
                path.pop(0)
            waypoint = path[0] if path else (bot.x, bot.y)
        dx, dy = waypoint[0]-bot.x, waypoint[1]-bot.y
        norm = max(1, math.hypot(dx, dy))
        bot.dx, bot.dy = dx/norm, dy/norm
