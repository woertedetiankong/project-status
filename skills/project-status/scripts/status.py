#!/usr/bin/env python3
"""project-status: one local page that shows what your AI agents are doing on a project and what waits for you.

  status.py open  [folder]           open the page (starts the local program if it is not running)
  status.py all                      open the page with every project, and print what waits in each (JSON)
  status.py brief [folder]           what an AI should name or put in plain words (JSON)
  status.py note  <folder> '<json>'  save those names and words (without the JSON it is read from standard input)
  status.py project [folder]         what an AI reads to write or update the overview of the whole project (JSON)
  status.py change [folder] [ref]    what git says about one change: uncommitted work, a commit, a branch or a..b (JSON)
  status.py page  <folder> <ref> '<json>'  check and keep the page about that change, and open it
  status.py stop                     stop the local program

Python 3.9 or later, nothing to install. It listens on this computer only, sends nothing anywhere, and only reads the records of
Claude Code, Codex and Antigravity, and the project's git. What it writes is in ~/.project-status.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from board import HOME, Board, clean, id_of, inside, load, merge, notes_of, root_of, save  # noqa: E402
from change import Change, Refused, page_of, pages, shot, write  # noqa: E402
from overview import uncovered  # noqa: E402

def build() -> str:
    """Differs after an update, so that a program still running from before is replaced."""
    mark = hashlib.sha256()
    for name in sorted(os.listdir(HERE)):
        if name.endswith('.py'):
            with open(os.path.join(HERE, name), 'rb') as file:
                mark.update(file.read())
    return mark.hexdigest()[:12]


VERSION = build()
PORT = 4517
IDLE = 3 * 3600  # with no page open for this long, the program ends itself
SERVER, PROJECTS = os.path.join(HOME, 'server.json'), os.path.join(HOME, 'projects.json')


def projects() -> list:
    """Every project whose status was opened and whose folder is still there. `where` tells apart those with the same name."""
    found = [{'id': key, 'root': root, 'name': os.path.basename(root)} for key, root in load(PROJECTS, {}).items() if os.path.isdir(root)]
    names = [one['name'] for one in found]
    return [{**one, 'where': os.path.dirname(one['root']) if names.count(one['name']) > 1 else ''} for one in found]


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    boards: dict = {}
    lock = threading.Lock()
    used = time.time()

    def log_message(self, *args) -> None:
        pass

    def board(self, query: dict):
        return self.board_of((query.get('p') or [''])[0])

    def board_of(self, key: str):
        root = load(PROJECTS, {}).get(key)
        if not root:
            return None
        with self.lock:
            if key not in self.boards:
                self.boards[key] = Board(root)
            return self.boards[key]

    def summary(self, board) -> dict:
        nested = [self.board_of(one['id']) for one in projects() if one['id'] != board.id and inside(one['root'], board.root)]
        for one in nested:
            one.state()
        return board.summary(nested)

    def send(self, code: int, body: bytes = b'', kind: str = 'application/json', **more) -> None:
        self.send_response(code)
        for name, value in {'Content-Type': kind, 'Content-Length': str(len(body)), 'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff',
                            'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY', **more}.items():
            self.send_header(name.replace('_', '-'), value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def ours(self) -> bool:
        """Only this computer's own address: another site cannot reach the page under a name of its own."""
        port = self.server.server_address[1]
        if self.headers.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}'):
            return True
        self.send(403, b'{}')
        return False

    def do_GET(self) -> None:
        if not self.ours():
            return
        Handler.used = time.time()
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path == '/api/hello':
            return self.send(200, json.dumps({'project-status': VERSION, 'here': HERE}).encode())
        if url.path in ('/', '/change'):
            with open(os.path.join(HERE, 'change.html' if url.path == '/change' else 'page.html' if query.get('p') else 'all.html'), 'rb') as file:
                return self.send(200, file.read(), 'text/html; charset=utf-8', Content_Security_Policy="default-src 'none'; img-src 'self' data:; media-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if url.path == '/api/projects':
            return self.send(200, json.dumps([{key: one[key] for key in ('id', 'name', 'where')} for one in projects()], ensure_ascii=False).encode())
        if url.path == '/api/all':
            return self.send(200, json.dumps([{'project': one['root'], **self.summary(self.board_of(one['id']))} for one in projects()], ensure_ascii=False).encode())
        board = self.board(query)
        if board is None:
            return self.send(404, b'{}')
        if url.path == '/api/summary':
            return self.send(200, json.dumps(self.summary(board), ensure_ascii=False).encode())
        if url.path == '/api/state':
            body = json.dumps({**board.state(), 'many': len(projects()) > 1, 'changes': [{key: one[key] for key in ('id', 'title', 'row', 'at')} for one in pages(board.id)]}, ensure_ascii=False).encode()
            tag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
            return self.send(304, ETag=tag) if self.headers.get('If-None-Match') == tag else self.send(200, body, ETag=tag)
        if url.path == '/api/brief':
            return self.send(200, json.dumps(board.brief(), ensure_ascii=False).encode())
        change = (query.get('c') or [''])[0]
        if url.path == '/api/change':
            page = page_of(board.root, change)
            return self.send(200 if page else 404, json.dumps(page or {}, ensure_ascii=False).encode())
        if url.path == '/api/project':
            return self.send(200, json.dumps(board.facts(), ensure_ascii=False).encode())
        if url.path == '/still':
            name, about = (query.get('f') or [''])[0], notes_of(board.id)['about'] or {}
            return self.file(os.path.join(HOME, 'about', board.id, name) if any(name in one['kept'] for one in about.get('features', [])) else None)
        if url.path == '/shot':
            return self.file(shot(board.root, change, (query.get('n') or [''])[0]))
        if url.path == '/file':
            return self.file(board.files.get((query.get('i') or [''])[0]))
        self.send(404, b'{}')

    do_HEAD = do_GET

    def file(self, path) -> None:
        if not path or not os.path.isfile(path):
            return self.send(404, b'{}')
        size, kind = os.path.getsize(path), mimetypes.guess_type(path)[0] or 'application/octet-stream'
        asked = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range') or '')
        start, end = 0, size - 1
        if asked and any(asked.groups()):
            first, last = asked.groups()
            start, end = (int(first), min(int(last or end), end)) if first else (max(0, size - int(last)), end)
            if start > end:
                return self.send(416, Content_Range=f'bytes */{size}')
        self.send_response(206 if asked else 200)
        for name, value in {'Content-Type': kind, 'Content-Length': end - start + 1, 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-cache',
                            'X-Content-Type-Options': 'nosniff', **({'Content-Range': f'bytes {start}-{end}/{size}'} if asked else {})}.items():
            self.send_header(name, str(value))
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(path, 'rb') as file:
            file.seek(start)
            left = end - start + 1
            while left > 0:
                part = file.read(min(left, 1 << 18))
                if not part:
                    break
                try:
                    self.wfile.write(part)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(part)

    def do_POST(self) -> None:
        if not self.ours():
            return
        size = int(self.headers.get('Content-Length') or 0)
        if self.headers.get('X-Project-Status') != '1' or size > 1_000_000:
            self.close_connection = True
            return self.send(403, b'{}')
        body = self.rfile.read(size)
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/api/stop':
            try:
                said = json.loads(body)
                assert isinstance(said, dict)
            except (ValueError, AssertionError):
                return self.send(400, b'{}')
            token = getattr(self.server, 'stop_token', '')
            if not token or not hmac.compare_digest(str(said.get('stop', '')), token):
                return self.send(403, b'{}')
            self.send(200, b'{}')
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        board = self.board(urllib.parse.parse_qs(url.query))
        if board is None or url.path != '/api/done':
            return self.send(404, b'{}')
        try:
            said = json.loads(body)
            key, back = said['key'], said.get('undo') is True
            assert isinstance(key, str)
        except (ValueError, KeyError, TypeError, AssertionError):
            return self.send(400, b'{}')
        with board.lock:
            merge(board.id, {'undone' if back else 'done': [key]})
        self.send(200, b'{}')


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy: it is this computer


def ask(path: str, port: int, timeout: float = 90):
    with DIRECT.open(f'http://127.0.0.1:{port}{path}', timeout=timeout) as answer:
        return json.load(answer)


def running(any_version: bool = False):
    """The port of our running program, or None."""
    port = load(SERVER, {}).get('port')
    try:
        said = ask('/api/hello', port, 2).get('project-status') if port else None
        return port if said and (any_version or said == VERSION) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def start() -> int:
    port = running()
    if port:
        return port
    stop()
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    extra = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    with open(os.path.join(HOME, 'log.txt'), 'ab') as log:
        program = subprocess.Popen([sys.executable, os.path.realpath(__file__), 'serve'], stdin=subprocess.DEVNULL, stdout=log, stderr=log, **extra)
    until = time.time() + 20
    while time.time() < until:
        time.sleep(0.1)
        port = running()
        if port:
            return port
        if program.poll() is not None:
            break
    sys.exit(f"The local program did not start. Its messages are in {os.path.join(HOME, 'log.txt')}")


def stop() -> bool:
    port, info = running(True), load(SERVER, {})
    pid, token = info.get('pid'), info.get('stop')
    if not port:
        return False
    if token:
        try:
            req = urllib.request.Request(f'http://127.0.0.1:{port}/api/stop', data=json.dumps({'stop': token}).encode(),
                                         headers={'X-Project-Status': '1'}, method='POST')
            with DIRECT.open(req, timeout=2):
                pass
        except (OSError, urllib.error.URLError):
            pass
        for _ in range(20):
            if not running(True):
                return True
            time.sleep(0.1)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(30):
            if not running(True):
                return True
            time.sleep(0.1)
    return not running(True)


class Server(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Without the look-up of this computer's name that Python does here: it can take many seconds, and nothing uses it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve() -> None:
    for port in [int(os.environ.get('PROJECT_STATUS_PORT') or PORT), 0]:
        try:
            server = Server(('127.0.0.1', port), Handler)
            break
        except OSError:
            continue
    else:
        sys.exit('No free port.')
    server.daemon_threads = True
    server.stop_token = secrets.token_hex(16)
    save(SERVER, {'port': server.server_address[1], 'pid': os.getpid(), 'stop': server.stop_token})

    def watch() -> None:
        while time.time() - Handler.used < IDLE:
            time.sleep(30)
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    server.serve_forever()
    server.server_close()  # first, so that a newer program can have the address
    for board in list(Handler.boards.values()):
        with board.lock:
            if board.slow:
                board.keep()


def show(url: str) -> None:
    if not os.environ.get('PROJECT_STATUS_NO_BROWSER'):
        webbrowser.open(url)
    print(url)


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    what = sys.argv[1] if len(sys.argv) > 1 else 'open'
    if what in ('-h', '--help', 'help') or what not in ('open', 'all', 'brief', 'note', 'project', 'change', 'page', 'stop', 'serve'):
        return print(__doc__)
    if what == 'serve':
        return serve()
    if what == 'stop':
        return print('Stopped.' if stop() else 'It was not running.')
    if what == 'all':
        port = start()
        show(f'http://127.0.0.1:{port}/')
        return print(json.dumps(ask('/api/all', port), ensure_ascii=False, indent=1))
    root = root_of(sys.argv[2] if len(sys.argv) > 2 else '.')
    if os.path.dirname(root) == root or clean(root) == clean(os.path.expanduser('~')):
        sys.exit('Name the project folder: this is your whole home folder. For every project at once: status.py all')
    key, known = id_of(root), load(PROJECTS, {})
    if known.get(key) != root:
        save(PROJECTS, {**known, key: root})
    if what == 'note':
        try:
            notes = merge(key, json.loads(sys.argv[3]) if len(sys.argv) > 3 else json.load(sys.stdin), root)
        except ValueError as error:
            sys.exit(f'Not saved: {error}')
        print(f"Saved: {len(notes['rows'])} rows, {len(notes['talks'])} conversations placed.")
        return print(f"Overview: {len(notes['about']['features'])} features. {uncovered(root, notes['about'])}") if notes['about'] else None
    if what == 'change':
        try:
            return print(json.dumps(Change(root, sys.argv[3] if len(sys.argv) > 3 else '').facts(), ensure_ascii=False, indent=1))
        except Refused as error:
            sys.exit(str(error))
    where = f'/?p={key}'
    if what == 'page':
        try:
            ref = sys.argv[3] if len(sys.argv) > 3 else ''
            page = write(root, ref, json.loads(sys.argv[4]) if len(sys.argv) > 4 else json.load(sys.stdin))
        except ValueError as error:
            sys.exit(f'Not saved: {error}')
        where = f"/change?p={key}&c={page['id']}"
    port = start()
    if what in ('brief', 'project'):
        return print(json.dumps(ask(f'/api/{what}?p={key}', port), ensure_ascii=False, indent=1))
    show(f'http://127.0.0.1:{port}{where}')


if __name__ == '__main__':
    main()
