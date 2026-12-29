"""Отдельная браузерная игра. Запуск: python3 web_game.py --host 127.0.0.1 --port 8000.
Только стандартная библиотека; сервер авторитетный, игровой TCP скрыт на loopback.
"""
import argparse
import asyncio
import contextlib
import json
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from arena_core import ArenaServer, read_message, send_message, close_writer, validate_input

ROOT = Path(__file__).resolve().parent
MAX_BODY = 4096


class Session:
    def __init__(self, reader, writer, welcome):
        self.reader, self.writer = reader, writer
        self.welcome = welcome
        self.state = None
        self.touched = time.monotonic()
        self.lock = asyncio.Lock()
        self.closed = False
        self.task = asyncio.create_task(self.receive())

    async def receive(self):
        try:
            while True:
                self.state = await read_message(self.reader)
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            self.closed = True
        finally:
            await close_writer(self.writer)

    async def close(self):
        self.closed = True
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await close_writer(self.writer)


class WebGame:
    def __init__(self):
        self.game = ArenaServer(bot_count=3)
        self.sessions = {}
        self.http = None
        self.cleaner = None
        self.handlers = set()

    async def start(self, host, port):
        await self.game.start('127.0.0.1', 0)
        self.game_port = self.game.listener.sockets[0].getsockname()[1]
        self.http = await asyncio.start_server(self.handle, host, port, limit=16384)
        self.cleaner = asyncio.create_task(self.clean_sessions())
        actual = self.http.sockets[0].getsockname()[1]
        print(f'Веб-игра: http://{host if host != "0.0.0.0" else "127.0.0.1"}:{actual}', flush=True)
        return actual

    async def clean_sessions(self):
        while True:
            await asyncio.sleep(3)
            for token, session in list(self.sessions.items()):
                if session.closed or time.monotonic() - session.touched > 15:
                    self.sessions.pop(token, None)
                    await session.close()

    async def route(self, method, path, headers, body):
        if method == 'GET' and path == '/':
            return 200, 'text/html; charset=utf-8', (ROOT / 'web' / 'index.html').read_bytes()
        if method == 'GET' and path == '/renderer.js':
            return 200, 'text/javascript; charset=utf-8', (ROOT / 'web' / 'renderer.js').read_bytes()
        if method == 'GET' and path == '/health':
            return 200, 'application/json', {'ok': True, 'players': len(self.game.players)}
        if method == 'GET' and path == '/favicon.ico':
            return 204, 'text/plain', b''
        if method != 'POST' or not path.startswith('/api/'):
            return 404, 'application/json', {'error': 'Не найдено'}
        # Cross-origin ввод/подключение запрещены; CORS сервер не выдаёт.
        origin = headers.get('origin')
        if origin and urlsplit(origin).netloc != headers.get('host', ''):
            return 403, 'application/json', {'error': 'Недопустимый Origin'}
        if headers.get('content-type', '').split(';')[0] != 'application/json':
            return 415, 'application/json', {'error': 'Нужен application/json'}
        msg = json.loads(body)
        if not isinstance(msg, dict):
            raise ValueError('Нужен JSON-объект')
        if path == '/api/join':
            # В ядре тоже действует ограничение восьми подключений.
            if len(self.sessions) >= 8:
                return 409, 'application/json', {'error': 'Арена заполнена (8 игроков)'}
            reader, writer = await asyncio.open_connection('127.0.0.1', self.game_port)
            try:
                welcome = await read_message(reader)
                if welcome.get('type') != 'welcome':
                    await close_writer(writer)
                    return 409, 'application/json', {'error': welcome.get('message', 'Отказ')}
                token = secrets.token_urlsafe(32)
                self.sessions[token] = Session(reader, writer, welcome)
                return 200, 'application/json', {'token': token, 'world': welcome}
            except BaseException:
                await close_writer(writer)
                raise
        token = headers.get('authorization', '').removeprefix('Bearer ')
        session = self.sessions.get(token)
        if session is None or session.closed:
            return 401, 'application/json', {'error': 'Соединение потеряно. Подключитесь снова.'}
        session.touched = time.monotonic()
        if path == '/api/leave':
            self.sessions.pop(token, None)
            await session.close()
            return 200, 'application/json', {'ok': True}
        if path == '/api/bots':
            count = msg.get('count')
            if type(count) is not int or not 0 <= count <= 3:
                return 400, 'application/json', {'error': 'Число ботов должно быть целым от 0 до 3'}
            self.game.bot_count = count
            return 200, 'application/json', {'count': count}
        if path == '/api/restart':
            if self.game.winner is None:
                return 409, 'application/json', {'error': 'Матч ещё не завершён'}
            self.game.restart_match()
            return 200, 'application/json', {'ok': True}
        if path == '/api/input':
            validate_input(msg)
            async with session.lock:
                await send_message(session.writer, msg)
            return 200, 'application/json', {'state': session.state}
        return 404, 'application/json', {'error': 'Не найдено'}

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        status, kind, data = 500, 'application/json', {'error': 'Ошибка сервера'}
        try:
            raw = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 5)
            lines = raw.decode('iso-8859-1').split('\r\n')
            method, target, version = lines[0].split()
            headers = {}
            for line in lines[1:]:
                if line:
                    key, value = line.split(':', 1)
                    if key.lower() in headers:
                        raise ValueError('Повторяющийся заголовок')
                    headers[key.lower()] = value.strip()
            if 'transfer-encoding' in headers:
                raise ValueError('Chunked не поддерживается')
            size = int(headers.get('content-length', '0'))
            if not 0 <= size <= MAX_BODY:
                raise ValueError('Слишком большой запрос')
            body = await asyncio.wait_for(reader.readexactly(size), 5) if size else b''
            status, kind, data = await self.route(method, urlsplit(target).path, headers, body)
        except (ValueError, UnicodeError, asyncio.LimitOverrunError):
            status, kind, data = 400, 'application/json', {'error': 'Некорректный запрос'}
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            status, kind, data = 408, 'application/json', {'error': 'Соединение прервано'}
        except Exception as exc:
            print(f'Ошибка HTTP: {type(exc).__name__}', flush=True)
        try:
            payload = data if isinstance(data, bytes) else json.dumps(
                data, ensure_ascii=False, allow_nan=False).encode('utf-8')
            reasons = {200: 'OK', 204: 'No Content', 400: 'Bad Request', 401: 'Unauthorized',
                       403: 'Forbidden', 404: 'Not Found', 408: 'Request Timeout',
                       409: 'Conflict', 415: 'Unsupported Media Type', 500: 'Internal Server Error'}
            header = (f'HTTP/1.1 {status} {reasons[status]}\r\nContent-Type: {kind}\r\n'
                      f'Content-Length: {len(payload)}\r\nConnection: close\r\n'
                      'Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n'
                      'Cross-Origin-Resource-Policy: same-origin\r\n'
                      "Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline';"
                      "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
                      "frame-ancestors 'none'\r\n\r\n")
            writer.write(header.encode('ascii') + payload)
            await asyncio.wait_for(writer.drain(), 2)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            await close_writer(writer)
            self.handlers.discard(task)

    async def stop(self):
        if self.http:
            self.http.close()
            await self.http.wait_closed()
        if self.cleaner:
            self.cleaner.cancel()
            await asyncio.gather(self.cleaner, return_exceptions=True)
        for task in list(self.handlers):
            task.cancel()
        await asyncio.gather(*list(self.handlers), return_exceptions=True)
        for session in list(self.sessions.values()):
            await session.close()
        await self.game.stop()


async def main(host, port):
    app = WebGame()
    try:
        await app.start(host, port)
        print('Управление: WASD / стрелки, мышь, ЛКМ / пробел. Остановка: Ctrl+C.', flush=True)
        await asyncio.Event().wait()
    finally:
        await app.stop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Браузерный 2D arena-шутер')
    parser.add_argument('--host', default='127.0.0.1', help='Для доверенной LAN: 0.0.0.0')
    parser.add_argument('--port', default=8000, type=int)
    args = parser.parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main(args.host, args.port))
