"""Offline tests for the shared HTML live workbench built into the PixelPad MCP.

All canvases, seeds, state directories and screenshots live in temporary
directories owned by each test; no real Canvases/History, browser profile or
user configuration is touched. Browser tests use a temporary headless
profile and the workbench auto-open is either disabled or redirected to a
recording test double, so no real browser window is popped.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / 'skills' / 'draw-pixel-art'
MCP_SCRIPT = SKILL_DIR / 'scripts' / 'pixelpad_mcp.py'
WORKBENCH_SERVER = SKILL_DIR / 'scripts' / 'pixelpad_workbench' / 'server.js'
PROBE_SCRIPT = REPO_ROOT / 'tests' / 'workbench_browser_probe.js'


def _find_node() -> str | None:
    found = shutil.which('node')
    if found:
        return found
    if os.name == 'nt':
        for base in (os.environ.get('ProgramFiles', r'C:\Program Files'),
                     os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')):
            candidate = Path(base) / 'nodejs' / 'node.exe'
            if candidate.is_file():
                return str(candidate)
    return None


def _find_browser() -> str | None:
    candidates: list[str] = []
    if os.environ.get('PIXELPAD_BROWSER_EXE'):
        candidates.append(os.environ['PIXELPAD_BROWSER_EXE'])
    if os.name == 'nt':
        for base in (os.environ.get('ProgramFiles'), os.environ.get('ProgramFiles(x86)'), os.environ.get('LOCALAPPDATA')):
            if not base:
                continue
            candidates.append(str(Path(base) / 'Google' / 'Chrome' / 'Application' / 'chrome.exe'))
            candidates.append(str(Path(base) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'))
    else:
        candidates.extend([
            '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/microsoft-edge',
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        ])
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


NODE_EXE = _find_node()
BROWSER_EXE = _find_browser()


def _texts(result: dict) -> str:
    return '\n'.join(block['text'] for block in result['content'] if block['type'] == 'text')


def _root_key(root: Path) -> str:
    normalized = os.path.normcase(str(root.resolve()))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:24]


def _registry_path(state_dir: Path, root: Path) -> Path:
    return state_dir / f'{_root_key(root)}.json'


def _read_registry(state_dir: Path, root: Path) -> dict | None:
    path = _registry_path(state_dir, root)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if type(data.get('port')) is not int or not (1 <= data['port'] <= 65535):
        return None
    for key in ('publish_token', 'view_token'):
        if not isinstance(data.get(key), str) or not data[key]:
            return None
    return data


def _wait_registry(state_dir: Path, root: Path, timeout: float = 8.0) -> dict:
    path = _registry_path(state_dir, root)
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = _read_registry(state_dir, root)
        if data:
            return data
        time.sleep(0.03)
    raise AssertionError(f'workbench registry did not appear at {path}')


def _wait_registry_gone(state_dir: Path, root: Path, *, port: int | None = None, timeout: float = 5.0) -> None:
    path = _registry_path(state_dir, root)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not path.exists():
            if port is None:
                return
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                    pass
            except OSError:
                return
        time.sleep(0.03)
    raise AssertionError(f'workbench registry or port did not shut down: {path}')


def _wait_for(predicate, timeout: float = 5.0, message: str = 'condition'):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = predicate()
        except Exception as error:  # noqa: BLE001 - diagnostic only
            last = error
        if last:
            return last
        time.sleep(0.03)
    raise AssertionError(f'timed out waiting for {message}; last={last!r}')


def _http_status(port: int, method: str, path: str, *, body: bytes | None = None,
                 headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2.5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def _write_seed_canvas(path: Path, width: int = 4, height: int = 4) -> None:
    doc = {
        'format': 'pixelpad/2',
        'width': width,
        'height': height,
        'palette': ['transparent', '#E03030'],
        'grid': [[0] * width for _ in range(height)],
        'objects': {},
        'owners': None,
        'design': {
            'goal': 'seed', 'stage': 'foundation', 'must_keep': [], 'features': [],
            'composition': '', 'relations': [], 'todo': [],
        },
        'state': {'rev': 0, 'locked': False},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


class SseCollector:
    """Minimal chunked-SSE reader over a raw socket (no third-party deps)."""

    def __init__(self, port: int, token: str):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=3.0)
        request = (
            f'GET /events?token={token} HTTP/1.1\r\n'
            f'Host: 127.0.0.1:{port}\r\n'
            'Accept: text/event-stream\r\n'
            'Connection: keep-alive\r\n\r\n'
        ).encode('ascii')
        self.sock.sendall(request)
        self.sock.settimeout(0.2)
        raw = b''
        deadline = time.time() + 4.0
        while b'\r\n\r\n' not in raw:
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                if time.time() > deadline:
                    raise AssertionError('SSE headers timeout')
                continue
            if not chunk:
                raise AssertionError('SSE connection closed before headers')
            raw += chunk
            if time.time() > deadline:
                raise AssertionError('SSE headers timeout')
        head, rest = raw.split(b'\r\n\r\n', 1)
        status_line = head.split(b'\r\n', 1)[0]
        if b' 200 ' not in status_line:
            self.sock.close()
            raise AssertionError(f'SSE rejected: {status_line!r}')
        self.chunked = b'transfer-encoding: chunked' in head.lower()
        self._raw = rest
        self._sse_buf = b''
        self._stop = False
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _decode(self) -> bytes:
        if not self.chunked:
            data, self._raw = self._raw, b''
            return data
        out = b''
        while True:
            idx = self._raw.find(b'\r\n')
            if idx < 0:
                break
            try:
                size = int(self._raw[:idx].split(b';')[0], 16)
            except ValueError:
                self._raw = self._raw[idx + 2:]
                continue
            if size == 0:
                self._raw = self._raw[idx + 2:]
                break
            end = idx + 2 + size
            if len(self._raw) < end + 2:
                break
            out += self._raw[idx + 2:end]
            self._raw = self._raw[end + 2:]
        return out

    def _consume(self) -> None:
        data = self._decode()
        if not data:
            return
        self._sse_buf += data
        while b'\n\n' in self._sse_buf:
            frame, self._sse_buf = self._sse_buf.split(b'\n\n', 1)
            payload = None
            for line in frame.split(b'\n'):
                if line.startswith(b'data: '):
                    payload = line[6:].strip()
            if not payload:
                continue
            try:
                event = json.loads(payload.decode('utf-8'))
            except Exception:  # noqa: BLE001
                continue
            with self.cond:
                self.events.append(event)
                self.cond.notify_all()

    def _run(self) -> None:
        self._consume()
        while not self._stop:
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            self._raw += chunk
            self._consume()

    def wait(self, predicate, *, timeout: float = 5.0, start: int = 0) -> dict:
        deadline = time.time() + timeout
        with self.cond:
            while True:
                for event in self.events[start:]:
                    try:
                        matched = predicate(event)
                    except (IndexError, KeyError, TypeError):
                        matched = False
                    if matched:
                        return event
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise AssertionError(f'SSE state did not match in {timeout}s; events={len(self.events)}')
                self.cond.wait(remaining)

    def state_count(self) -> int:
        with self.cond:
            return len(self.events)

    def latest(self) -> dict | None:
        with self.cond:
            return self.events[-1] if self.events else None

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.0)


class McpClient:
    def __init__(self, script: Path, cwd: Path, env_extra: dict[str, str]):
        env = os.environ.copy()
        for key in (
            'PIXELPAD_MCP_ROOT', 'PIXELPAD_ARCHIVE_DIR', 'PIXELPAD_WORKBENCH',
            'PIXELPAD_WORKBENCH_OPEN', 'PIXELPAD_WORKBENCH_STATE_DIR',
            'PIXELPAD_WORKBENCH_NODE', 'PIXELPAD_WORKBENCH_OPENER',
        ):
            env.pop(key, None)
        env['PYTHONUTF8'] = '1'
        env.update(env_extra)
        self.proc = subprocess.Popen(
            [sys.executable, '-X', 'utf8', str(script)],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
        )
        self._next_id = 0
        self.closed = False
        self.trailing = ''
        self.stderr_text = ''
        self.returncode: int | None = None

    def _write(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict | None = None) -> None:
        message: dict = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            message['params'] = params
        self._write(message)

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message: dict = {'jsonrpc': '2.0', 'id': self._next_id, 'method': method}
        if params is not None:
            message['params'] = params
        self._write(message)
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            self.close()
            raise AssertionError(f'MCP closed unexpectedly; trailing={self.trailing!r} stderr={self.stderr_text!r}')
        return json.loads(line)

    def initialize(self) -> None:
        result = self.request('initialize', {'protocolVersion': '2025-03-26'})['result']
        assert result['serverInfo']['name'] == 'pixelpad', result
        self.notify('notifications/initialized')
        assert self.request('ping')['result'] == {}

    def call(self, name: str, arguments: dict) -> dict:
        response = self.request('tools/call', {'name': name, 'arguments': arguments})
        if 'error' in response:
            raise AssertionError(f'JSON-RPC error: {response["error"]}')
        return response['result']

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.returncode = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.returncode = self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.trailing = self.proc.stdout.read()
        if self.proc.stderr:
            self.stderr_text = self.proc.stderr.read()
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream and not stream.closed:
                stream.close()


@unittest.skipUnless(NODE_EXE, 'Node.js runtime is not available')
class WorkbenchTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._base_tmp = tempfile.TemporaryDirectory(prefix='pixelpad_wb_test_')
        self.base = Path(self._base_tmp.name).resolve()
        self.root = self.base / 'root'
        self.root.mkdir()
        self.state = self.base / 'state'
        self.state.mkdir()
        self.clients: list[McpClient] = []
        self.collectors: list[SseCollector] = []

    def tearDown(self) -> None:
        for collector in self.collectors:
            collector.close()
        for client in self.clients:
            client.close()
        deadline = time.time() + 3.0
        while time.time() < deadline and any(self.state.glob('*.json')):
            time.sleep(0.05)
        try:
            self._base_tmp.cleanup()
        except Exception:  # noqa: BLE001 - best effort cleanup after failures
            pass

    def env_base(self, open_mode: str = '0', **extra: str) -> dict[str, str]:
        env = {
            'PIXELPAD_MCP_ROOT': str(self.root),
            'PIXELPAD_WORKBENCH_STATE_DIR': str(self.state),
            'PIXELPAD_WORKBENCH_NODE': NODE_EXE or '',
            'PIXELPAD_WORKBENCH_OPEN': open_mode,
        }
        env.update(extra)
        return env

    def start_client(self, *, cwd: Path | None = None, env: dict[str, str]) -> McpClient:
        cwd = cwd or self.base
        cwd.mkdir(parents=True, exist_ok=True)
        client = McpClient(MCP_SCRIPT, cwd, env)
        self.clients.append(client)
        client.initialize()
        return client

    def collector(self, reg: dict) -> SseCollector:
        collector = SseCollector(reg['port'], reg['view_token'])
        self.collectors.append(collector)
        return collector

    def make_opener(self) -> tuple[Path, Path]:
        log_path = self.base / 'opened.log'
        opener = self.base / 'opener.js'
        opener.write_text(
            "const fs = require('node:fs');\n"
            f"fs.appendFileSync({json.dumps(str(log_path))}, process.argv[2] + '\\n');\n",
            encoding='utf-8',
        )
        return opener, log_path

    def create_board(self, client: McpClient, name: str, size: str, palette: str,
                     strokes: list[str] | None = None) -> None:
        opened = client.call('pixelpad_open', {
            'action': 'create', 'canvas': name, 'size': size, 'palette': palette, 'preview_mode': 'none',
        })
        self.assertFalse(opened['isError'], _texts(opened))
        if strokes:
            painted = client.call('pixelpad_paint', {
                'canvas': name, 'strokes': strokes, 'preview_mode': 'none',
            })
            self.assertFalse(painted['isError'], _texts(painted))


class TestWorkbenchLifecycle(WorkbenchTestBase):
    def test_auto_open_once_branch_first_lifecycle_and_session_reset(self) -> None:
        opener, log_path = self.make_opener()
        env = self.env_base(
            '1',
            PIXELPAD_WORKBENCH_OPENER=str(opener),
        )
        cwd_a = self.base / 'client_a'
        _write_seed_canvas(self.root / 'seed.json')

        client = self.start_client(cwd=cwd_a, env=env)
        listing = client.request('tools/list')['result']['tools']
        self.assertEqual({tool['name'] for tool in listing}, {
            'pixelpad_open', 'pixelpad_paint', 'pixelpad_meta', 'pixelpad_inspect',
            'pixelpad_view', 'pixelpad_undo', 'pixelpad_export',
        })
        self.assertNotIn('workbench', json.dumps(listing, ensure_ascii=False).lower())

        # initialize / tools/list / read-only open / failed paint must not open a browser.
        opened_old = client.call('pixelpad_open', {'action': 'open', 'canvas': 'seed.json', 'preview_mode': 'none'})
        self.assertFalse(opened_old['isError'], _texts(opened_old))
        self.assertNotIn('127.0.0.1', _texts(opened_old))
        bad = client.call('pixelpad_paint', {
            'canvas': 'seed.json', 'strokes': ['rect 9 9 2 2 1'], 'preview_mode': 'none',
        })
        self.assertTrue(bad['isError'])
        time.sleep(0.35)
        self.assertFalse(log_path.exists(), 'Read-only/failed calls must not auto-open a browser')
        failed_create = client.call('pixelpad_open', {
            'action': 'create', 'canvas': 'seed.json', 'size': '4x4', 'palette': '1=#E03030', 'preview_mode': 'none',
        })
        self.assertTrue(failed_create['isError'])
        time.sleep(0.25)
        self.assertFalse(log_path.exists(), 'Failed create must not auto-open a browser')

        reg = _wait_registry(self.state, self.root)
        sse = self.collector(reg)
        sse.wait(lambda state: state['cards'] == [])

        # First successful creation in this session is a branch that creates a new canvas.
        branched = client.call('pixelpad_open', {
            'action': 'branch', 'canvas': 'seed.json', 'destination': 'boards/branch-first.json', 'preview_mode': 'none',
        })
        self.assertFalse(branched['isError'], _texts(branched))
        lines = _wait_for(lambda: (self._lines(log_path) if len(self._lines(log_path)) >= 1 else None),
                          message='first browser auto-open')
        self.assertEqual(len(lines), 1)
        match = re.fullmatch(r'http://127\.0\.0\.1:(\d+)/#t=([0-9a-f]+)', lines[0])
        self.assertIsNotNone(match, lines[0])
        self.assertEqual(int(match.group(1)), reg['port'])
        self.assertEqual(match.group(2), reg['view_token'])
        self.assertNotIn(reg['publish_token'], lines[0])
        self.assertNotIn('127.0.0.1', _texts(branched))
        self.assertNotIn(reg['view_token'], _texts(branched))

        state1 = sse.wait(lambda state: len(state['cards']) == 1)
        card = state1['cards'][0]
        self.assertEqual(set(card.keys()), {'number', 'width', 'height', 'palette', 'grid', 'rev', 'updatedAt'})
        self.assertEqual(card['number'], 1)
        self.assertEqual((card['width'], card['height']), (4, 4))
        dumped = json.dumps(state1)
        self.assertNotIn(str(self.root), dumped)
        self.assertNotIn('branch-first', dumped)
        self.assertNotIn('seed', dumped)

        # Relative canvas names resolve against PIXELPAD_MCP_ROOT, not the process cwd.
        self.assertTrue((self.root / 'boards' / 'branch-first.json').is_file())
        self.assertFalse((cwd_a / 'boards').exists())

        # Second create and another branch add cards without another popup.
        created = client.call('pixelpad_open', {
            'action': 'create', 'canvas': 'boards/02-second.json', 'size': '8x8',
            'palette': '1=#30B050', 'preview_mode': 'none',
        })
        self.assertFalse(created['isError'], _texts(created))
        second_branch = client.call('pixelpad_open', {
            'action': 'branch', 'canvas': 'boards/02-second.json', 'destination': 'boards/03-third.json',
            'preview_mode': 'none',
        })
        self.assertFalse(second_branch['isError'], _texts(second_branch))
        state3 = sse.wait(lambda state: len(state['cards']) == 3)
        self.assertEqual([item['number'] for item in state3['cards']], [1, 2, 3])
        time.sleep(0.3)
        self.assertEqual(len(self._lines(log_path)), 1, 'Only the first create opens a browser')

        # A second MCP process on the same root shares the workbench and does not pop another browser.
        client_b = self.start_client(cwd=self.base / 'client_b', env=env)
        created_b = client_b.call('pixelpad_open', {
            'action': 'create', 'canvas': 'boards/05-other-process.json', 'size': '8x8',
            'palette': '1=#3040E0', 'preview_mode': 'none',
        })
        self.assertFalse(created_b['isError'], _texts(created_b))
        four = sse.wait(lambda state: len(state['cards']) == 4)
        self.assertEqual([item['number'] for item in four['cards']], [1, 2, 3, 4])
        time.sleep(0.3)
        self.assertEqual(len(self._lines(log_path)), 1, 'Shared workbench opens a browser only once per cycle')

        # Duplicate create fails and must not add a card or push a new frame.
        before = sse.state_count()
        duplicate = client.call('pixelpad_open', {
            'action': 'create', 'canvas': 'boards/02-second.json', 'size': '8x8', 'preview_mode': 'none',
        })
        self.assertTrue(duplicate['isError'])
        time.sleep(0.35)
        self.assertEqual(sse.state_count(), before)
        self.assertEqual(len(self._lines(log_path)), 1)

        painted = client.call('pixelpad_paint', {
            'canvas': 'boards/02-second.json', 'strokes': ['px 1 1 1'], 'preview_mode': 'none',
        })
        self.assertFalse(painted['isError'], _texts(painted))
        self.assertNotIn('127.0.0.1', _texts(painted))
        state4 = sse.wait(lambda state: len(state['cards']) == 4 and state['cards'][1]['rev'] == 1)
        self.assertEqual(state4['cards'][1]['grid'][0], 1)

        sse.close()
        client.close()
        client_b.close()
        self.assertEqual(client.returncode, 0)
        self.assertEqual(client_b.returncode, 0)
        self.assertEqual(client.trailing, '', 'Workbench must never write to stdio stdout')
        self.assertEqual(client_b.trailing, '')
        self.assertEqual(client.stderr_text, '')
        _wait_registry_gone(self.state, self.root, port=reg['port'])

        # A new service cycle starts empty, with fresh tokens, and opens once again on its first create.
        client2 = self.start_client(cwd=cwd_a, env=env)
        reg2 = _wait_registry(self.state, self.root)
        self.assertNotEqual(reg2['view_token'], reg['view_token'])
        sse2 = self.collector(reg2)
        sse2.wait(lambda state: state['cards'] == [])
        old_unused = client2.call('pixelpad_open', {
            'action': 'open', 'canvas': 'boards/02-second.json', 'preview_mode': 'none',
        })
        self.assertFalse(old_unused['isError'], _texts(old_unused))
        time.sleep(0.25)
        self.assertEqual(len(self._lines(log_path)), 1, 'Opening an old canvas in the new cycle must not open or add cards')

        created_new = client2.call('pixelpad_open', {
            'action': 'create', 'canvas': 'boards/04-new.json', 'size': '8x8',
            'palette': '1=#E03030', 'preview_mode': 'none',
        })
        self.assertFalse(created_new['isError'], _texts(created_new))
        lines2 = _wait_for(lambda: (self._lines(log_path) if len(self._lines(log_path)) >= 2 else None),
                           message='second cycle auto-open')
        self.assertEqual(len(lines2), 2)
        match2 = re.fullmatch(r'http://127\.0\.0\.1:(\d+)/#t=([0-9a-f]+)', lines2[1])
        self.assertIsNotNone(match2)
        self.assertEqual(int(match2.group(1)), reg2['port'])
        self.assertEqual(match2.group(2), reg2['view_token'])

        new_state = sse2.wait(lambda state: len(state['cards']) == 1)
        self.assertEqual(new_state['cards'][0]['number'], 1)
        self.assertEqual((new_state['cards'][0]['width'], new_state['cards'][0]['height']), (8, 8))
        status, _ = _http_status(reg2['port'], 'GET', f"/events?token={reg['view_token']}")
        self.assertEqual(status, 403)

        sse2.close()
        client2.close()
        self.assertEqual(client2.trailing, '')
        self.assertEqual(client2.stderr_text, '')
        _wait_registry_gone(self.state, self.root, port=reg2['port'])

    def test_read_only_session_opens_no_browser_and_releases(self) -> None:
        opener, log_path = self.make_opener()
        env = self.env_base('1', PIXELPAD_WORKBENCH_OPENER=str(opener))
        client = self.start_client(env=env)
        listing = client.request('tools/list')['result']['tools']
        self.assertEqual(len(listing), 7)
        reg = _wait_registry(self.state, self.root)
        sse = self.collector(reg)
        sse.wait(lambda state: state['cards'] == [])
        sse.close()
        time.sleep(0.2)
        self.assertFalse(log_path.exists())
        client.close()
        self.assertEqual(client.trailing, '')
        self.assertEqual(client.returncode, 0)
        _wait_registry_gone(self.state, self.root, port=reg['port'], timeout=4.5)

    @staticmethod
    def _lines(path: Path) -> list[str]:
        if not path.exists():
            return []
        return [line for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


class TestWorkbenchConvergence(WorkbenchTestBase):
    def test_two_processes_share_bridge_updates_undo_noop_and_reconnect(self) -> None:
        _write_seed_canvas(self.root / 'old' / 'previous.json')
        env = self.env_base('0')
        cwd_a = self.base / 'cwd_a'
        cwd_b = self.base / 'cwd_b'
        client_a = self.start_client(cwd=cwd_a, env=env)
        reg = _wait_registry(self.state, self.root)
        sse = self.collector(reg)
        sse.wait(lambda state: state['cards'] == [])

        # Opening/painting a pre-existing canvas from an earlier cycle never adds it.
        opened = client_a.call('pixelpad_open', {'action': 'open', 'canvas': 'old/previous.json', 'preview_mode': 'none'})
        self.assertFalse(opened['isError'], _texts(opened))
        painted_old = client_a.call('pixelpad_paint', {
            'canvas': 'old/previous.json', 'strokes': ['px 1 1 1'], 'preview_mode': 'none',
        })
        self.assertFalse(painted_old['isError'], _texts(painted_old))
        time.sleep(0.45)
        self.assertEqual(sse.state_count(), 1)
        self.assertEqual(sse.latest()['cards'], [])

        client_b = self.start_client(cwd=cwd_b, env=env)

        # Same stem under different relative directories -> distinct cards; relative paths resolve against root.
        self.create_board(client_a, 'fern/work/01-base.json', '8x8', '1=#E03030;2=#F4C44E')
        self.create_board(client_b, 'mist/work/01-base.json', '8x8', '1=#30B050;2=#232732')
        self.assertTrue((self.root / 'fern' / 'work' / '01-base.json').is_file())
        self.assertTrue((self.root / 'mist' / 'work' / '01-base.json').is_file())
        self.assertFalse((cwd_a / 'fern').exists())
        self.assertFalse((cwd_b / 'mist').exists())

        state2 = sse.wait(lambda state: len(state['cards']) == 2)
        self.assertEqual([card['number'] for card in state2['cards']], [1, 2])
        for card in state2['cards']:
            self.assertEqual(set(card.keys()), {'number', 'width', 'height', 'palette', 'grid', 'rev', 'updatedAt'})
        dumped = json.dumps(state2)
        for secret in (str(self.root), '01-base', 'fern', 'mist', 'work/'):
            self.assertNotIn(secret, dumped)

        # Active push after paint from process A.
        painted_a = client_a.call('pixelpad_paint', {
            'canvas': 'fern/work/01-base.json',
            'strokes': ['rect 1 1 4 4 1'],
            'preview_mode': 'none',
        })
        self.assertFalse(painted_a['isError'], _texts(painted_a))
        state3 = sse.wait(lambda state: len(state['cards']) == 2 and state['cards'][0]['rev'] == 1)
        self.assertEqual(state3['cards'][0]['grid'][0], 1)
        self.assertEqual(state3['cards'][1]['rev'], 0)
        self.assertEqual([card['number'] for card in state3['cards']], [1, 2])

        # Active push after paint from process B; stable card order preserved.
        painted_b = client_b.call('pixelpad_paint', {
            'canvas': 'mist/work/01-base.json',
            'strokes': ['px 8 8 2'],
            'preview_mode': 'none',
        })
        self.assertFalse(painted_b['isError'], _texts(painted_b))
        state4 = sse.wait(lambda state: state['cards'][1]['rev'] == 1 and state['cards'][1]['grid'][-1] == 2)
        self.assertEqual([card['number'] for card in state4['cards']], [1, 2])
        self.assertEqual(state4['cards'][0]['grid'][0], 1)

        # Undo pushes the committed post-undo state.
        undone = client_a.call('pixelpad_undo', {
            'canvas': 'fern/work/01-base.json', 'steps': 1, 'preview_mode': 'none',
        })
        self.assertFalse(undone['isError'], _texts(undone))
        state5 = sse.wait(
            lambda state: state['cards'][0]['rev'] == 2 and all(value == 0 for value in state['cards'][0]['grid'])
        )
        self.assertEqual(state5['cards'][1]['rev'], 1)

        # Visual meta mutation (delete owned pixels) pushes an update.
        paint_obj = client_a.call('pixelpad_paint', {
            'canvas': 'fern/work/01-base.json',
            'strokes': ['obj box', 'px 2 2 1'],
            'preview_mode': 'none',
        })
        self.assertFalse(paint_obj['isError'], _texts(paint_obj))
        sse.wait(lambda state: state['cards'][0]['rev'] == 3 and state['cards'][0]['grid'][9] == 1)
        deleted = client_a.call('pixelpad_meta', {
            'canvas': 'fern/work/01-base.json',
            'obj_op': {'action': 'delete', 'id': 'box', 'erase': True},
        })
        self.assertFalse(deleted['isError'], _texts(deleted))
        sse.wait(lambda state: state['cards'][0]['rev'] == 4 and state['cards'][0]['grid'][9] == 0)

        # Layer visibility commit also pushes an update.
        lay = client_b.call('pixelpad_paint', {
            'canvas': 'mist/work/01-base.json',
            'preview_mode': 'none',
            'ops': [{'layer': 'fg', 'ops': [{'op': 'rect', 'x': 1, 'y': 1, 'w': 2, 'h': 2, 'index': 1}]}],
        })
        self.assertFalse(lay['isError'], _texts(lay))
        state_layer = sse.wait(lambda state: state['cards'][1]['rev'] == 2 and state['cards'][1]['grid'][0] == 1)
        hidden = client_b.call('pixelpad_paint', {
            'canvas': 'mist/work/01-base.json',
            'preview_mode': 'none',
            'ops': [{'op': 'layer_hide', 'id': 'fg'}],
        })
        self.assertFalse(hidden['isError'], _texts(hidden))
        state_hidden = sse.wait(lambda state: state['cards'][1]['rev'] == 3 and state['cards'][1]['grid'][0] == 0)
        self.assertEqual(len(state_hidden['cards']), 2)

        # No-op commit, failed batch and dry-run must not create new SSE frames.
        before_count = sse.state_count()
        noop = client_a.call('pixelpad_paint', {
            'canvas': 'fern/work/01-base.json', 'strokes': ['px 1 1 0'], 'preview_mode': 'none',
        })
        self.assertFalse(noop['isError'], _texts(noop))
        self.assertIn('No changes', _texts(noop))
        failed = client_a.call('pixelpad_paint', {
            'canvas': 'fern/work/01-base.json', 'strokes': ['rect 9 9 2 2 1'], 'preview_mode': 'none',
        })
        self.assertTrue(failed['isError'])
        dried = client_a.call('pixelpad_paint', {
            'canvas': 'fern/work/01-base.json', 'strokes': ['px 1 1 1'], 'dry_run': True, 'preview_mode': 'none',
        })
        self.assertFalse(dried['isError'], _texts(dried))
        self.assertIn('Dry run', _texts(dried))
        failed_undo = client_a.call('pixelpad_undo', {
            'canvas': 'fern/work/01-base.json', 'steps': 99, 'preview_mode': 'none',
        })
        self.assertTrue(failed_undo['isError'])
        time.sleep(0.55)
        self.assertEqual(sse.state_count(), before_count, 'No-op/failure/dry-run must not broadcast frames')

        # Reconnect receives the latest complete state.
        latest = sse.latest()
        sse.close()
        sse2 = self.collector(reg)
        restored = sse2.wait(lambda state: len(state['cards']) == 2
                             and state['cards'][0]['rev'] == latest['cards'][0]['rev']
                             and state['cards'][1]['rev'] == latest['cards'][1]['rev'])
        self.assertEqual(restored, latest)

        # One client leaving keeps the workbench alive for the other.
        client_a.close()
        time.sleep(0.45)
        self.assertTrue(_registry_path(self.state, self.root).exists())
        self.assertEqual(_http_status(reg['port'], 'GET', f"/health?token={reg['publish_token']}")[0], 200)
        continued = client_b.call('pixelpad_paint', {
            'canvas': 'mist/work/01-base.json',
            'preview_mode': 'none',
            'ops': [{'layer': 'base', 'ops': [{'op': 'px', 'x': 1, 'y': 8, 'index': 1}]}],
        })
        self.assertFalse(continued['isError'], _texts(continued))
        sse2.wait(lambda state: state['cards'][1]['rev'] == 4 and state['cards'][1]['grid'][56] == 1)
        self.assertEqual(len(sse2.latest()['cards']), 2)

        # The last client leaving shuts down SSE/port/Node and clears this service-cycle state.
        sse2.close()
        client_b.close()
        self.assertEqual(client_b.trailing, '')
        _wait_registry_gone(self.state, self.root, port=reg['port'])
        self.assertFalse(_registry_path(self.state, self.root).exists())


class TestWorkbenchFailureIsolation(WorkbenchTestBase):
    def test_disabled_env_and_bridge_failures_never_block_paint(self) -> None:
        opener, log_path = self.make_opener()

        # 1) PIXELPAD_WORKBENCH=0 disables the whole workbench.
        disabled_env = self.env_base('1', PIXELPAD_WORKBENCH='0', PIXELPAD_WORKBENCH_OPENER=str(opener))
        client = self.start_client(env=disabled_env)
        self.create_board(client, 'disabled.json', '8x8', '1=#E03030', ['rect 1 1 2 2 1'])
        time.sleep(0.3)
        self.assertFalse(log_path.exists())
        self.assertEqual(list(self.state.glob('*.json')), [])
        client.close()
        self.assertEqual(client.trailing, '')
        self.assertEqual(client.returncode, 0)

        # 2) Missing Node runtime: every MCP operation still completes, no popup, no registry.
        missing_state = self.base / 'state_missing'
        missing_state.mkdir()
        missing_env = self.env_base(
            '1',
            PIXELPAD_WORKBENCH_STATE_DIR=str(missing_state),
            PIXELPAD_WORKBENCH_NODE=str(self.base / 'no-such-node.exe'),
            PIXELPAD_WORKBENCH_OPENER=str(opener),
        )
        client_missing = self.start_client(env=missing_env)
        listing = client_missing.request('tools/list')['result']['tools']
        self.assertEqual(len(listing), 7)
        self.assertNotIn('workbench', json.dumps(listing, ensure_ascii=False).lower())
        resource_response = client_missing.request('resources/list')
        self.assertIn('error', resource_response)
        self.assertEqual(resource_response['error']['code'], -32601)

        created = client_missing.call('pixelpad_open', {
            'action': 'create', 'canvas': 'missing-node.json', 'size': '8x8',
            'palette': '1=#E03030', 'preview_mode': 'none',
        })
        self.assertFalse(created['isError'], _texts(created))
        painted = client_missing.call('pixelpad_paint', {
            'canvas': 'missing-node.json', 'strokes': ['px 1 1 1'], 'preview_mode': 'none',
        })
        self.assertFalse(painted['isError'], _texts(painted))
        self.assertIn('Committed r1', _texts(painted))
        undone = client_missing.call('pixelpad_undo', {
            'canvas': 'missing-node.json', 'steps': 1, 'preview_mode': 'none',
        })
        self.assertFalse(undone['isError'], _texts(undone))
        inspected = client_missing.call('pixelpad_inspect', {'canvas': 'missing-node.json', 'mode': 'layers'})
        self.assertFalse(inspected['isError'], _texts(inspected))
        exported = client_missing.call('pixelpad_export', {'canvas': 'missing-node.json', 'scale': 2})
        self.assertFalse(exported['isError'], _texts(exported))
        self.assertTrue((self.root / 'missing-node.png').is_file())
        for result in (created, painted, undone, inspected, exported):
            self.assertNotIn('127.0.0.1', _texts(result))
            self.assertNotIn('workbench', _texts(result).lower())
        time.sleep(0.35)
        self.assertFalse(log_path.exists())
        self.assertEqual(list(missing_state.glob('*.json')), [])
        client_missing.close()
        self.assertEqual(client_missing.trailing, '')

        # 3) Bridge spawn failure (state path is a file): painting still succeeds with no popup.
        bad_state = self.base / 'state-is-a-file'
        bad_state.write_text('not a directory', encoding='utf-8')
        bad_env = self.env_base(
            '1',
            PIXELPAD_WORKBENCH_STATE_DIR=str(bad_state),
            PIXELPAD_WORKBENCH_OPENER=str(opener),
        )
        client_bad = self.start_client(env=bad_env)
        self.create_board(client_bad, 'bad-state.json', '8x8', '1=#E03030', ['px 2 2 1'])
        time.sleep(0.4)
        self.assertFalse(log_path.exists())
        client_bad.close()
        self.assertEqual(client_bad.trailing, '')
        self.assertEqual(client_bad.returncode, 0)

        # 4) Missing/failing desktop opener must not affect the bridge or painting.
        noopener_state = self.base / 'state_noopener'
        noopener_state.mkdir()
        noopener_env = self.env_base(
            '1',
            PIXELPAD_WORKBENCH_STATE_DIR=str(noopener_state),
            PIXELPAD_WORKBENCH_OPENER=str(self.base / 'missing-opener.exe'),
        )
        client_noopener = self.start_client(env=noopener_env)
        noopener_reg = _wait_registry(noopener_state, self.root)
        self.create_board(client_noopener, 'no-desktop.json', '8x8', '1=#E03030', ['px 1 1 1'])
        time.sleep(0.4)
        self.assertEqual(_http_status(
            noopener_reg['port'], 'GET', f"/health?token={noopener_reg['publish_token']}",
        )[0], 200)
        painted_after = client_noopener.call('pixelpad_paint', {
            'canvas': 'no-desktop.json', 'strokes': ['px 2 1 1'], 'preview_mode': 'none',
        })
        self.assertFalse(painted_after['isError'], _texts(painted_after))
        client_noopener.close()
        self.assertEqual(client_noopener.trailing, '')
        _wait_registry_gone(noopener_state, self.root, port=noopener_reg['port'])

        # 5) If the Node bridge dies mid-session, MCP operations still complete and the helper recovers.
        crash_state = self.base / 'state_crash'
        crash_state.mkdir()
        crash_env = self.env_base('0', PIXELPAD_WORKBENCH_STATE_DIR=str(crash_state))
        client_crash = self.start_client(env=crash_env)
        crash_reg = _wait_registry(crash_state, self.root)
        self.create_board(client_crash, 'crash.json', '8x8', '1=#E03030', ['px 1 1 1'])
        time.sleep(0.3)
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(crash_reg['pid']), '/F'], capture_output=True, timeout=10)
        else:
            os.kill(crash_reg['pid'], 9)

        def replacement_registry() -> dict | None:
            data = _read_registry(crash_state, self.root)
            if data and data['publish_token'] != crash_reg['publish_token']:
                return data
            return None

        replacement = _wait_for(replacement_registry, timeout=7.0, message='replacement workbench bridge')
        self.assertEqual(_http_status(
            replacement['port'], 'GET', f"/health?token={replacement['publish_token']}",
        )[0], 200)
        started = time.time()
        painted_crash = client_crash.call('pixelpad_paint', {
            'canvas': 'crash.json', 'strokes': ['px 2 1 1'], 'preview_mode': 'none',
        })
        self.assertFalse(painted_crash['isError'], _texts(painted_crash))
        self.assertLess(time.time() - started, 5.0)
        undone_crash = client_crash.call('pixelpad_undo', {
            'canvas': 'crash.json', 'steps': 1, 'preview_mode': 'none',
        })
        self.assertFalse(undone_crash['isError'], _texts(undone_crash))
        client_crash.close()
        self.assertEqual(client_crash.trailing, '')
        _wait_registry_gone(crash_state, self.root, port=replacement['port'], timeout=6.0)


@unittest.skipUnless(NODE_EXE and BROWSER_EXE, 'Node.js and a Chromium-based browser are required')
class TestWorkbenchBrowser(WorkbenchTestBase):
    def test_browser_layout_pixels_controls_security_and_screenshot(self) -> None:
        env = self.env_base('0')
        client = self.start_client(env=env)
        reg = _wait_registry(self.state, self.root)
        sse = self.collector(reg)
        sse.wait(lambda state: state['cards'] == [])

        screenshot_path = Path(os.environ.get('PIXELPAD_WORKBENCH_SCREENSHOT_PATH') or (self.base / 'workbench.png'))
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)

        def run_probe(expected: int, shot: Path) -> dict:
            cmd = [
                NODE_EXE, str(PROBE_SCRIPT),
                '--url', f"http://127.0.0.1:{reg['port']}/#t={reg['view_token']}",
                '--screenshot', str(shot),
                '--expected-cards', str(expected),
                '--width', '1440', '--height', '1000', '--narrow-width', '720',
                '--browser', BROWSER_EXE,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, encoding='utf-8')
            self.assertEqual(proc.returncode, 0, f'probe failed: stderr={proc.stderr[-2000:]}')
            data = json.loads(proc.stdout)
            self.assertTrue(shot.is_file(), f'missing screenshot {shot}')
            with Image.open(shot) as image:
                self.assertEqual(image.size, (1440, 1000))
            return data

        # One card layout.
        self.create_board(client, 'fern/work/one.json', '8x8', '1=#E03030;2=#F4C44E', ['rect 1 1 4 4 1', 'px 5 5 2'])
        sse.wait(lambda state: len(state['cards']) == 1)
        one = run_probe(1, self.base / 'shot-1.png')
        self.assertEqual(one['baseline']['countDataset'], '1')
        self.assertEqual(one['baseline']['columnCount'], 1)
        self.assertEqual(len(one['baseline']['cards']), 1)
        card1 = one['baseline']['cards'][0]
        self.assertEqual(card1['title'], '画板 01')
        self.assertEqual(card1['chips'][0], '8×8')
        self.assertEqual(card1['chips'][1], 'r1')
        self.assertRegex(card1['chips'][2], r'^\d{1,2}:\d{2}:\d{2}$')
        self.assertEqual(card1['canvasBacking'], {'width': 8, 'height': 8})
        self.assertEqual(card1['pixel00'], [224, 48, 48, 255])
        self.assertEqual(card1['pixel22'], [224, 48, 48, 255])
        self.assertTrue(one['baseline']['emptyHidden'])
        self.assertGreaterEqual(card1['canvasCss']['width'], 8)
        self.assertEqual(card1['canvasCss']['width'], card1['canvasCss']['height'])
        self.assertLessEqual(card1['cardRect']['width'], 760)

        # Two card layout.
        self.create_board(client, 'mist/work/two.json', '8x8', '1=#30B050;2=#232732', ['rect 2 2 4 4 1'])
        sse.wait(lambda state: len(state['cards']) == 2)
        two = run_probe(2, self.base / 'shot-2.png')
        self.assertEqual(two['baseline']['countDataset'], '2')
        self.assertEqual(two['baseline']['columnCount'], 2)
        self.assertEqual([card['title'] for card in two['baseline']['cards']], ['画板 01', '画板 02'])
        self.assertEqual(two['baseline']['cards'][1]['pixel00'], [0, 0, 0, 0])
        self.assertEqual(two['baseline']['cards'][1]['pixel22'], [48, 176, 80, 255])
        self.assertLess(two['narrow']['columnCount'], two['baseline']['columnCount'])
        self.assertLessEqual(two['narrow']['scrollWidth'], two['narrow']['innerWidth'] + 1)

        # Three card layout + final report screenshot.
        self.create_board(client, 'fern/work/three.json', '16x16', '1=#3040E0;2=#F4C44E', ['rect 1 1 8 8 1'])
        sse.wait(lambda state: len(state['cards']) == 3)
        three = run_probe(3, screenshot_path)
        baseline = three['baseline']
        self.assertEqual(baseline['countDataset'], '3')
        self.assertEqual(baseline['columnCount'], 3)
        self.assertEqual([card['title'] for card in baseline['cards']], ['画板 01', '画板 02', '画板 03'])
        self.assertEqual(baseline['cards'][2]['canvasBacking'], {'width': 16, 'height': 16})
        self.assertEqual(baseline['cards'][2]['pixel00'], [48, 64, 224, 255])
        self.assertEqual(baseline['cards'][2]['pixel22'], [48, 64, 224, 255])
        self.assertEqual(three['toggles'], {
            'darkOk': True, 'lightOk': True, 'checkerOk': True, 'actualZoomOk': True, 'fitZoomOk': True,
        })
        self.assertLess(three['narrow']['columnCount'], baseline['columnCount'])
        self.assertLessEqual(three['narrow']['scrollWidth'], three['narrow']['innerWidth'] + 1)
        self.assertEqual(three['restored']['columnCount'], 3)
        self.assertEqual(three['restored']['countDataset'], '3')

        # Card rectangles are inside the viewport and do not overlap.
        rects = [card['cardRect'] for card in baseline['cards']]
        for rect in rects:
            self.assertGreaterEqual(rect['x'], 0)
            self.assertGreaterEqual(rect['y'], 0)
            self.assertLessEqual(rect['x'] + rect['width'], 1440)
            self.assertLessEqual(rect['y'] + rect['height'], 1000)
        for index, first in enumerate(rects):
            for second in rects[index + 1:]:
                overlap_x = min(first['x'] + first['width'], second['x'] + second['width']) - max(first['x'], second['x'])
                overlap_y = min(first['y'] + first['height'], second['y'] + second['height']) - max(first['y'], second['y'])
                self.assertFalse(overlap_x > 0 and overlap_y > 0, f'cards overlap: {first} {second}')

        self.assertGreater(screenshot_path.stat().st_size, 10_000)
        with Image.open(screenshot_path) as shot:
            self.assertEqual(shot.size, (1440, 1000))

        # Read-only browser token cannot publish frames or hold leases; publish token can only ingest snapshots.
        port = reg['port']
        # The stream endpoint answers 200 for the valid view token (covered via SseCollector).
        self.assertEqual(_http_status(port, 'GET', f"/events?token={'0' * len(reg['view_token'])}")[0], 403)
        self.assertEqual(_http_status(port, 'GET', '/events')[0], 403)
        self.assertEqual(_http_status(port, 'GET', f"/lease?token={reg['view_token']}")[0], 403)
        self.assertEqual(_http_status(port, 'GET', f"/health?token={reg['view_token']}")[0], 403)
        post_headers = {'Content-Type': 'application/json'}
        self.assertEqual(_http_status(
            port, 'POST', f"/event?token={reg['view_token']}", body=b'{}', headers=post_headers,
        )[0], 403)
        before = sse.state_count()
        publish_unknown = json.dumps({
            'kind': 'update', 'key': 'a' * 24,
            'snapshot': {'width': 2, 'height': 2, 'palette': ['transparent', '#FFFFFF'], 'grid': [0, 0, 0, 0], 'rev': 0},
        }).encode('utf-8')
        status, _ = _http_status(
            port, 'POST', f"/event?token={reg['publish_token']}", body=publish_unknown, headers=post_headers,
        )
        self.assertEqual(status, 200)
        time.sleep(0.25)
        self.assertEqual(sse.state_count(), before, 'Unknown-key updates must be ignored without broadcast')

        # Static surface is whitelisted only; no directories, arbitrary files or edit endpoints.
        status, page = _http_status(port, 'GET', '/')
        self.assertEqual(status, 200)
        self.assertIn('PixelPad 实时工作台', page.decode('utf-8'))
        for path in ('/workbench.css', '/workbench.js'):
            self.assertEqual(_http_status(port, 'GET', path)[0], 200)
        for path in ('/server.js', '/pixelpad_mcp.py', '/../pixelpad_mcp.py', '/%2e%2e/README.md', '/api/paint', '/events/../server.js'):
            self.assertEqual(_http_status(port, 'GET', path)[0], 404, path)

        sse.close()
        client.close()
        self.assertEqual(client.trailing, '')
        _wait_registry_gone(self.state, self.root, port=reg['port'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
