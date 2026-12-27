"""Optional zero-dependency local stdio MCP server for PixelPad v2 (pixelpad/2).

Shares 100% of canvas, layer, semantic object, history, and rendering logic
with pixelpad_core.py and pixelpad_render.py (pixelpad_ops.py validates JSON
op batches). Speaks JSON-RPC 2.0 over stdio (newline-delimited JSON) and
returns native MCP ImageContent blocks. All file arguments are confined to
the work root (PIXELPAD_MCP_ROOT, default current directory).

The MCP stdio transport never opens a network listener. An optional shared
HTML workbench (Node.js built-ins, 127.0.0.1 only) is started as a lightweight
event helper; disable it with PIXELPAD_WORKBENCH=0 and suppress its one-time
auto-open with PIXELPAD_WORKBENCH_OPEN=0. All diagnostic logs go to stderr.
Requires Python 3.10+; PNG image return requires Pillow 10.1+.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import inspect
import json
import os
import queue
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pixelpad_core as core
import pixelpad_ops as ops
import pixelpad_render as render

SERVER_NAME = 'pixelpad'
SERVER_VERSION = '2.1.0'
SUPPORTED_PROTOCOLS = ('2025-03-26', '2024-11-05')


TOOLS: list[dict[str, Any]] = [
    {
        'name': 'pixelpad_open',
        'description': (
            'Create a new pixelpad/2 canvas (action="create"), branch an existing canvas '
            '(action="branch"), or open an existing canvas (action="open") to recover its '
            'design brief, semantic objects, layer states, palette, and compact PNG preview.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['open', 'create', 'branch'], 'default': 'open'},
                'canvas': {'type': 'string', 'description': 'Path to .json canvas'},
                'destination': {'type': 'string', 'description': 'Destination .json path for action="branch"'},
                'size': {'type': 'string', 'default': '16x16', 'description': 'WIDTHxHEIGHT (1..128) for action="create"'},
                'palette': {'type': 'string', 'description': 'Initial palette e.g. "1=#C13436;2=#FBB244"'},
                'goal': {'type': 'string', 'description': 'Short drawing goal stored in design memory'},
                'stage': {'type': 'string', 'enum': list(core.VALID_STAGES)},
                'lock_shape': {'type': 'boolean'},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean', 'none'], 'default': 'checker'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_paint',
        'description': (
            'Apply one atomic edit batch (one save, one history node, at most one PNG preview by default). '
            'Send structured "ops" (preferred; layer-aware) or legacy string "strokes", never both. '
            'Returns a compact revision diff and layer summary; preview_mode="none" disables the image.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to .json canvas inside the MCP work root'},
                'ops': {
                    'type': 'array',
                    'minItems': 1,
                    'description': (
                        'Structured op objects, or {layer, ops:[...]} groups. Ops: '
                        'layer{id} selects/creates; layer_move{id?,layer?,dx,dy}; layer_order{id?,layer?,index}; '
                        'layer_hide/show/lock/unlock{id?,layer?}; colors{values:{idx:"#RRGGBB"}}; '
                        'obj{id,name?,parent?,kind?,role?,z?,notes?}; obj_none; px{x,y,index}; '
                        'row/col{x,y,indices|runs:[{index,count}]}; rect{x,y,w,h,index}; '
                        'fill{selector,index}; erase{selector}; replace{selector,from,to}; '
                        'assign{selector,id}; move{id,tree?,dx,dy}. Drawing/object ops accept layer. '
                        'selector is exactly one of {cells:[ids]},{rect:[x,y,w,h]},{obj:id},{tree:id},'
                        '{color:idx},{unassigned:true},{all:true}. Coordinates 1-based; index 0 is transparent.'
                    ),
                    'items': {'type': 'object'},
                },
                'strokes': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'Legacy unified stroke lines; mutually exclusive with ops.',
                },
                'obj': {'type': 'string', 'description': 'Optional active semantic object ID'},
                'expected_rev': {'type': 'integer', 'minimum': 0, 'description': 'Reject the batch unless the canvas is at this revision'},
                'dry_run': {'type': 'boolean', 'default': False},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean', 'none'], 'default': 'checker'},
                'preview_region': {
                    'type': 'array', 'items': {'type': 'integer'}, 'minItems': 4, 'maxItems': 4,
                    'description': 'Optional [x, y, w, h] 1-based crop rendered as the preview image',
                },
                'include_compare': {'type': 'boolean', 'default': False},
                'include_focus': {'type': 'boolean', 'default': False},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_meta',
        'description': (
            'Update persistent design memory (goal, stage, composition, must_keep, features, relations, todo, lock_shape) '
            'or manage semantic objects (set, rename, delete, lock, unlock, move). Returns updated summary '
            '(and ImageContent when pixels changed).'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'design': {
                    'type': 'object',
                    'properties': {
                        'goal': {'type': 'string'},
                        'stage': {'type': 'string', 'enum': list(core.VALID_STAGES)},
                        'composition': {'type': 'string'},
                        'must_keep': {'type': 'array', 'items': {'type': 'string'}},
                        'features': {'type': 'array', 'items': {'type': 'string'}},
                        'relations': {'type': 'array', 'items': {'type': 'string'}},
                        'todo': {'type': 'array', 'items': {'type': 'string'}},
                        'lock_shape': {'type': 'boolean'},
                    },
                },
                'obj_op': {
                    'type': 'object',
                    'properties': {
                        'action': {'type': 'string', 'enum': ['set', 'rename', 'delete', 'lock', 'unlock', 'move']},
                        'id': {'type': 'string'},
                        'new_id': {'type': 'string'},
                        'name': {'type': 'string'},
                        'parent': {'type': ['string', 'null']},
                        'kind': {'type': 'string', 'enum': list(core.VALID_KINDS)},
                        'role': {'type': 'string'},
                        'z': {'type': ['integer', 'null']},
                        'notes': {'type': 'string'},
                        'erase': {'type': 'boolean', 'default': False},
                        'dx': {'type': 'integer'},
                        'dy': {'type': 'integer'},
                        'tree': {'type': 'boolean', 'default': False},
                    },
                    'required': ['action', 'id'],
                },
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_inspect',
        'description': (
            'Text-only low-token inspection: full status + design + semantic objects (mode="status"), '
            'specific cell IDs (mode="ids"), one object (mode="obj"), bottom-to-top layer states '
            '(mode="layers"), undo history (mode="history"), or diff against another canvas (mode="diff").'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'mode': {'type': 'string', 'enum': ['status', 'ids', 'obj', 'layers', 'history', 'diff'], 'default': 'status'},
                'ids': {'type': 'string'},
                'obj': {'type': 'string'},
                'against': {'type': 'string'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_view',
        'description': (
            'Render an on-demand visual inspection view (checker, clean, native, gray, silhouette, '
            'numbered, grid, bg-pair, tile3x3, semantic, compare) without modifying the canvas. '
            'Supports auto-cropping to a semantic object via obj.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'mode': {
                    'type': 'string',
                    'enum': ['checker', 'clean', 'native', 'gray', 'silhouette', 'numbered', 'grid', 'bg-pair', 'tile3x3', 'semantic', 'compare'],
                    'default': 'checker',
                },
                'obj': {'type': 'string', 'description': 'Auto-crop around this semantic object ID with padding'},
                'pad': {'type': 'integer', 'default': 2},
                'region': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 4, 'maxItems': 4},
                'against': {'type': 'string', 'description': 'Optional canvas JSON for mode="compare"'},
                'diff': {'type': 'boolean', 'default': False},
                'bg': {'type': 'string'},
                'scale': {'type': 'integer'},
                'full': {'type': 'boolean', 'default': False},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_undo',
        'description': 'Atomically undo N edits (restoring pixels, layers, palette, semantic objects, design, and locks) and return the updated PNG.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'steps': {'type': 'integer', 'default': 1, 'minimum': 1},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean', 'none'], 'default': 'checker'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_export',
        'description': 'Write formal deliverable PNGs (1x native, clean scaled, optional checker/numbered) beside the canvas.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'scale': {'type': 'integer'},
                'bg': {'type': 'string'},
                'checker': {'type': 'boolean', 'default': False},
                'numbered': {'type': 'boolean', 'default': False},
                'full': {'type': 'boolean', 'default': False},
            },
            'required': ['canvas'],
        },
    },
]


def _text(text: str) -> dict[str, Any]:
    return {'type': 'text', 'text': text}


def _image(png_bytes: bytes) -> dict[str, Any]:
    return {
        'type': 'image',
        'data': base64.b64encode(png_bytes).decode('ascii'),
        'mimeType': 'image/png',
    }


def _work_root() -> Path:
    raw = os.environ.get('PIXELPAD_MCP_ROOT')
    root = Path(raw) if raw else Path.cwd()
    try:
        root = root.resolve(strict=True)
    except OSError as error:
        raise ValueError(f'Invalid MCP work root ({raw or root}): {error}') from error
    core.check(root.is_dir(), f'MCP work root is not a directory: {root}')
    return root


def _rooted_path(raw: Any, label: str) -> Path:
    core.check(isinstance(raw, str) and bool(raw.strip()), f'{label} must be a non-empty path string')
    root = _work_root()
    candidate = Path(raw)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    root_key = os.path.normcase(str(root))
    try:
        inside = os.path.commonpath([root_key, os.path.normcase(str(resolved))]) == root_key
    except ValueError:
        inside = False
    core.check(inside, f'{label} escapes the MCP work root ({root})')
    return resolved


def _canvas_arg(args: dict[str, Any]) -> Path:
    return _rooted_path(args.get('canvas'), 'canvas')


def _bool_arg(args: dict[str, Any], key: str, default: bool = False) -> bool:
    value = args.get(key, default)
    if value is None:
        return default
    core.check(isinstance(value, bool), f'{key} must be a boolean')
    return value


def _preview_mode(args: dict[str, Any]) -> str:
    mode = args.get('preview_mode', 'checker')
    if mode is None:
        mode = 'checker'
    core.check(mode in ('checker', 'clean', 'none'), 'preview_mode must be "checker", "clean", or "none"')
    return mode


def _expected_rev(args: dict[str, Any]) -> int | None:
    if 'expected_rev' not in args or args['expected_rev'] is None:
        return None
    value = args['expected_rev']
    core.check(type(value) is int and value >= 0, 'expected_rev must be a non-negative integer')
    return value


def _check_expected_rev(doc: dict[str, Any], expected_rev: int | None) -> None:
    if expected_rev is None:
        return
    actual = doc['state']['rev']
    core.check(actual == expected_rev, f'Stale canvas r{actual}: expected_rev={expected_rev} does not match current revision')


def _expected_rev_kwargs(expected_rev: int | None) -> dict[str, Any]:
    if expected_rev is None:
        return {}
    try:
        if 'expected_rev' in inspect.signature(core.commit_strokes).parameters:
            return {'expected_rev': expected_rev}
    except (TypeError, ValueError):
        pass
    return {}


def _preview_region_arg(args: dict[str, Any], doc: dict[str, Any]) -> tuple[int, int, int, int] | None:
    raw = args.get('preview_region')
    if raw is None:
        return None
    core.check(
        isinstance(raw, list) and len(raw) == 4 and all(type(v) is int for v in raw),
        'preview_region must be [x, y, w, h] integers',
    )
    region = (raw[0], raw[1], raw[2], raw[3])
    core.check(
        region[0] >= 1 and region[1] >= 1 and region[2] >= 1 and region[3] >= 1,
        'preview_region requires positive x, y, w, h (1-based coordinates)',
    )
    core.check_bounds(doc, *region)
    return region


# ---------------------------------------------------------------------------
# Optional shared live workbench (HTML/CSS/JS + Node built-in event bridge)
# ---------------------------------------------------------------------------

_WORKBENCH_DIR = Path(__file__).resolve().parent / 'pixelpad_workbench'
_WORKBENCH_SERVER = _WORKBENCH_DIR / 'server.js'
_WORKBENCH_QUEUE_LIMIT = 64


class _WorkbenchState:
    def __init__(self) -> None:
        self.enabled = False
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=_WORKBENCH_QUEUE_LIMIT)
        self.thread: threading.Thread | None = None
        self.spawned: list[Any] = []
        self.next_spawn_at = 0.0


_WORKBENCH = _WorkbenchState()


def _workbench_flag_disabled(name: str) -> bool:
    raw = os.environ.get(name)
    value = '1' if raw is None else raw
    return value.strip().lower() in ('0', 'false', 'off', 'no')


def _workbench_state_dir() -> Path:
    raw = os.environ.get('PIXELPAD_WORKBENCH_STATE_DIR', '').strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path(tempfile.gettempdir()) / 'pixelpad-workbench').resolve()


def _workbench_key(path: Path) -> str:
    normalized = os.path.normcase(str(path.resolve()))
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:24]


def _workbench_node() -> str | None:
    override = os.environ.get('PIXELPAD_WORKBENCH_NODE')
    if override is not None:
        candidate = override.strip()
        if not candidate:
            return None
        path = Path(candidate)
        if path.is_file():
            return str(path)
        found = shutil.which(candidate)
        return found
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


def _workbench_read_registry(root: Path) -> dict[str, Any] | None:
    try:
        path = _workbench_state_dir() / f'{_workbench_key(root)}.json'
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    port = data.get('port')
    publish_token = data.get('publish_token')
    view_token = data.get('view_token')
    if type(port) is not int or not (1 <= port <= 65535):
        return None
    if not (isinstance(publish_token, str) and publish_token and isinstance(view_token, str) and view_token):
        return None
    return data


def _workbench_health(reg: dict[str, Any]) -> bool:
    try:
        conn = http.client.HTTPConnection('127.0.0.1', int(reg['port']), timeout=0.5)
        try:
            conn.request('GET', f"/health?token={reg['publish_token']}")
            resp = conn.getresponse()
            resp.read()
            return resp.status == 200
        finally:
            conn.close()
    except Exception:
        return False


def _workbench_spawn(root: Path) -> None:
    node = _workbench_node()
    if not node or not _WORKBENCH_SERVER.is_file():
        return
    try:
        state_dir = _workbench_state_dir()
        state_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            node,
            str(_WORKBENCH_SERVER),
            '--state-dir', str(state_dir),
            '--key', _workbench_key(root),
            '--assets-dir', str(_WORKBENCH_DIR),
        ]
        kwargs: dict[str, Any] = {
            'cwd': str(_WORKBENCH_DIR),
            'env': os.environ.copy(),
            'stdin': subprocess.DEVNULL,
            'stdout': subprocess.DEVNULL,
            'stderr': subprocess.DEVNULL,
            'close_fds': True,
        }
        if os.name == 'nt':
            kwargs['creationflags'] = (
                getattr(subprocess, 'DETACHED_PROCESS', 0x8)
                | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x200)
            )
        else:
            kwargs['start_new_session'] = True
        _WORKBENCH.spawned.append(subprocess.Popen(cmd, **kwargs))
    except Exception:
        pass


def _workbench_reap(wb: _WorkbenchState) -> None:
    if wb.spawned:
        try:
            wb.spawned = [proc for proc in wb.spawned if proc.poll() is None]
        except Exception:
            pass


def _workbench_ensure_bridge(wb: _WorkbenchState, root: Path) -> dict[str, Any] | None:
    reg = _workbench_read_registry(root)
    if reg and _workbench_health(reg):
        return reg
    if not _workbench_node():
        return None
    now = time.monotonic()
    if now >= wb.next_spawn_at:
        wb.next_spawn_at = now + 2.0
        _workbench_spawn(root)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        reg = _workbench_read_registry(root)
        if reg and _workbench_health(reg):
            return reg
        time.sleep(0.03)
    return None


def _workbench_open_lease(reg: dict[str, Any]) -> socket.socket | None:
    try:
        port = int(reg['port'])
        token = reg['publish_token']
        sock = socket.create_connection(('127.0.0.1', port), timeout=0.8)
        sock.settimeout(0.8)
        request = (
            f'GET /lease?token={token} HTTP/1.1\r\n'
            f'Host: 127.0.0.1:{port}\r\n'
            'Connection: keep-alive\r\n\r\n'
        ).encode('ascii')
        sock.sendall(request)
        buffer = b''
        while b'\r\n\r\n' not in buffer and len(buffer) < 16384:
            chunk = sock.recv(1024)
            if not chunk:
                sock.close()
                return None
            buffer += chunk
        status_line = buffer.split(b'\r\n', 1)[0]
        if b' 200 ' not in status_line:
            sock.close()
            return None
        sock.settimeout(0.0)
        return sock
    except Exception:
        return None


def _workbench_lease_alive(sock: socket.socket | None) -> bool:
    if sock is None:
        return False
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return True
        return bool(sock.recv(4096))
    except (BlockingIOError, InterruptedError):
        return True
    except Exception:
        return False


def _workbench_post(reg: dict[str, Any], event: dict[str, Any]) -> bool:
    conn = None
    try:
        conn = http.client.HTTPConnection('127.0.0.1', int(reg['port']), timeout=0.8)
        body = json.dumps(event, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        conn.request(
            'POST',
            f"/event?token={reg['publish_token']}",
            body=body,
            headers={'Content-Type': 'application/json', 'Content-Length': str(len(body))},
        )
        resp = conn.getresponse()
        data = resp.read()
        return resp.status == 200 and b'"ok":true' in data.replace(b' ', b'')
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _workbench_snapshot(doc: dict[str, Any]) -> dict[str, Any]:
    width = int(doc['width'])
    height = int(doc['height'])
    composite = getattr(core, 'composite_grid', None)
    grid_rows = composite(doc) if callable(composite) else doc['grid']
    return {
        'width': width,
        'height': height,
        'palette': [str(value) for value in doc['palette']],
        'grid': [int(value) for row in grid_rows for value in row],
        'rev': int(doc['state']['rev']),
    }


def _workbench_worker(wb: _WorkbenchState) -> None:
    lease_sock: socket.socket | None = None
    reg: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    attempts = 0
    while True:
        try:
            _workbench_reap(wb)
            root = _work_root()
            if lease_sock is not None and not _workbench_lease_alive(lease_sock):
                try:
                    lease_sock.close()
                except Exception:
                    pass
                lease_sock = None
                reg = None
            if reg is None or lease_sock is None:
                if lease_sock is not None:
                    try:
                        lease_sock.close()
                    except Exception:
                        pass
                    lease_sock = None
                reg = _workbench_ensure_bridge(wb, root)
                if reg is not None:
                    lease_sock = _workbench_open_lease(reg)
                    if lease_sock is None:
                        reg = None
                if reg is None:
                    if pending is None:
                        try:
                            pending = wb.queue.get_nowait()
                        except queue.Empty:
                            pass
                    if pending is not None:
                        attempts += 1
                        if attempts >= 2:
                            pending = None
                            attempts = 0
                    time.sleep(0.25)
                    continue
            if pending is None:
                try:
                    pending = wb.queue.get(timeout=0.2)
                except queue.Empty:
                    continue
            doc = pending.get('doc')
            try:
                snapshot = _workbench_snapshot(doc)
            except Exception:
                pending = None
                attempts = 0
                continue
            event = {'kind': pending.get('kind', 'update'), 'key': pending.get('key'), 'snapshot': snapshot}
            if _workbench_post(reg, event):
                pending = None
                attempts = 0
            else:
                attempts += 1
                try:
                    lease_sock.close()
                except Exception:
                    pass
                lease_sock = None
                reg = None
                if attempts >= 2:
                    pending = None
                    attempts = 0
                time.sleep(0.1)
        except Exception:
            try:
                if lease_sock is not None:
                    lease_sock.close()
            except Exception:
                pass
            lease_sock = None
            reg = None
            time.sleep(0.25)


def _workbench_start() -> None:
    try:
        if _workbench_flag_disabled('PIXELPAD_WORKBENCH'):
            _WORKBENCH.enabled = False
            return
        wb = _WORKBENCH
        wb.enabled = True
        if wb.thread is not None:
            return
        wb.thread = threading.Thread(target=_workbench_worker, args=(wb,), name='pixelpad-workbench', daemon=True)
        wb.thread.start()
    except Exception:
        _WORKBENCH.enabled = False


def _workbench_emit(kind: str, canvas_path: Path, doc: dict[str, Any] | None) -> None:
    wb = _WORKBENCH
    try:
        if not wb.enabled or wb.thread is None or doc is None:
            return
        item = {'kind': kind, 'key': _workbench_key(canvas_path), 'doc': doc}
        try:
            wb.queue.put_nowait(item)
        except queue.Full:
            try:
                wb.queue.get_nowait()
            except queue.Empty:
                pass
            try:
                wb.queue.put_nowait(item)
            except queue.Full:
                pass
    except Exception:
        pass


def _append_preview(
    content: list[dict[str, Any]],
    doc: dict[str, Any],
    previews: dict[str, Any],
    preview_mode: str,
    preview_region: tuple[int, int, int, int] | None,
) -> None:
    if preview_mode == 'none':
        return
    mode = 'clean' if preview_mode == 'clean' else 'checker'
    if preview_region is not None:
        try:
            img = render.render_image(doc, mode=mode, region=preview_region)
            content.append(_image(render.image_to_png_bytes(img)))
        except Exception as error:
            content.append(_text(f'[preview failed: {error}]'))
        return
    files = previews.get('files', {})
    if files.get(mode) and Path(files[mode]).is_file():
        content.append(_image(Path(files[mode]).read_bytes()))
    elif previews.get('error'):
        content.append(_text(f"[preview failed, stale cleared: {previews['error']}]"))


def _render_block(doc: dict[str, Any], preview_mode: str = 'checker') -> tuple[dict[str, Any] | None, str | None]:
    if preview_mode == 'none':
        return None, None
    try:
        scale = render.smart_work_scale(doc['width'], doc['height'])
        mode = 'clean' if preview_mode == 'clean' else 'checker'
        img = render.render_image(doc, mode=mode, scale=scale)
        return _image(render.image_to_png_bytes(img)), None
    except Exception as error:
        return None, str(error)


def _compact_status_text(doc: dict[str, Any], undo_depth: int) -> str:
    st = core.canvas_status(doc, undo_depth=undo_depth)
    lines = [
        f"{st['width']}x{st['height']} | rev=r{st['rev']} | stage={st['stage']} | "
        f"locked={st['locked']} | undo={st['undo_depth']} | "
        f"opaque={st['opaque_cells']}/{st['total_cells']} (unassigned={st['unassigned_cells']}) | "
        f"used_colors={st['used_colors']}"
    ]
    layers = ops.layers_text(doc) if ops.core_supports_layers() else None
    if layers is not None:
        lines.append(f'Layers(bottom->top): {layers}')
    d = st['design']
    if d.get('goal'):
        lines.append(f"Goal: {d['goal']}")
    if d.get('must_keep'):
        lines.append('Must keep: ' + '; '.join(d['must_keep']))
    if d.get('relations'):
        lines.append('Relations: ' + '; '.join(d['relations']))
    if d.get('todo'):
        lines.append('Todo: ' + '; '.join(d['todo']))
    if st['objects']:
        objs = []
        for oid in sorted(st['objects'].keys()):
            o = st['objects'][oid]
            bbox = o['tree_bbox'] or o['bbox']
            btxt = f"({bbox[0]},{bbox[1]} {bbox[2]}x{bbox[3]})" if bbox else 'empty'
            objs.append(f"{oid}[{o['kind']},{o['tree_pixel_count']}px,{btxt}]")
        lines.append('Objects: ' + ', '.join(objs))
    return '\n'.join(lines)


def _handle_open(args: dict[str, Any]) -> dict[str, Any]:
    action = args.get('action', 'open')
    core.check(action in ('open', 'create', 'branch'), f'Unknown open action: {action!r}')
    canvas_path = _canvas_arg(args)
    preview_mode = _preview_mode(args)

    if action == 'create':
        doc = core.create_canvas(
            args.get('size', '16x16'),
            args.get('palette'),
            goal=args.get('goal', ''),
            stage=args.get('stage', 'foundation'),
        )
        core.save_canvas(canvas_path, doc, create=True)
        _workbench_emit('create', canvas_path, doc)
        prev = render.refresh_work_previews(canvas_path, doc, enabled=True)
        summary = f"Created {canvas_path}\n{_compact_status_text(doc, 0)}"
        target = doc
    elif action == 'branch':
        dest_path = _rooted_path(args.get('destination'), 'destination')
        src = core.load_canvas(canvas_path)
        copy_doc = core.clone_canvas(src, lock_shape=args.get('lock_shape'), stage=args.get('stage'))
        core.save_canvas(dest_path, copy_doc, create=True)
        _workbench_emit('create', dest_path, copy_doc)
        prev = render.refresh_work_previews(dest_path, copy_doc, enabled=True)
        summary = f"Branched {canvas_path} -> {dest_path}\n{_compact_status_text(copy_doc, 0)}"
        target = copy_doc
    else:
        target = core.load_canvas(canvas_path)
        hist = core.load_history(canvas_path, target['state']['rev'])
        prev = {'files': {}, 'error': None}
        summary = f"Opened {canvas_path}\n{_compact_status_text(target, len(hist))}"

    content: list[dict[str, Any]] = [_text(summary)]
    block, err = _render_block(target, preview_mode)
    if block:
        content.append(block)
    elif err or prev.get('error'):
        content.append(_text(f"[preview unavailable: {err or prev.get('error')}]"))
    return {'content': content, 'isError': False}


def _handle_paint(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    has_ops = args.get('ops') is not None
    has_strokes = args.get('strokes') is not None
    core.check(
        has_ops != has_strokes,
        'Provide exactly one of ops (structured JSON) or strokes (legacy strings), not both',
    )
    default_obj = args.get('obj')
    if default_obj is not None:
        core.check(isinstance(default_obj, str) and bool(default_obj.strip()), 'obj must be a non-empty string')
    dry_run = _bool_arg(args, 'dry_run', False)
    preview_mode = _preview_mode(args)
    include_compare = _bool_arg(args, 'include_compare', False)
    include_focus = _bool_arg(args, 'include_focus', False)
    core.check(
        not (preview_mode == 'none' and (include_compare or include_focus)),
        'preview_mode="none" conflicts with include_compare/include_focus',
    )
    expected_rev = _expected_rev(args)
    doc = core.load_canvas(canvas_path)
    _check_expected_rev(doc, expected_rev)
    preview_region = _preview_region_arg(args, doc)
    core.check(
        not (preview_mode == 'none' and preview_region is not None),
        'preview_mode="none" conflicts with preview_region',
    )

    if has_ops:
        core.check(
            ops.core_supports_layers(),
            'Structured ops require the layered pixelpad_core (layer stroke commands and layer_summaries); not available',
        )
        tokens = ops.lower_ops(args['ops'], doc=doc)
        source = 'ops'
    else:
        raw_strokes = args.get('strokes')
        core.check(
            isinstance(raw_strokes, list) and bool(raw_strokes) and all(isinstance(line, str) for line in raw_strokes),
            'strokes must be a non-empty list of strings',
        )
        tokens = [core.parse_stroke_line(line) for line in raw_strokes]
        source = 'strokes'

    commit_kwargs: dict[str, Any] = {
        'default_obj': default_obj,
        'dry_run': dry_run,
        'summary': f"mcp_paint({sum(1 for s in tokens if s)} {source})",
    }
    commit_kwargs.update(_expected_rev_kwargs(expected_rev))
    res, before, after = core.commit_strokes(canvas_path, tokens, **commit_kwargs)

    if dry_run:
        return {
            'content': [_text(
                f"Dry run (r{res['rev']}): would change visual={res['visual_changed']}, "
                f"index={res['index_changed']}, owner={res['owner_changed']}, palette={res['palette_changed']}."
            )],
            'isError': False,
        }
    if not res['committed']:
        return {'content': [_text(f"No changes; revision unchanged (r{res['rev']}).")], 'isError': False}

    _workbench_emit('update', canvas_path, after)
    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)
    bbox = res['bbox']
    btxt = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
    objs = ','.join(res['touched_objects']) or '-'
    summary = (
        f"Committed r{res['rev']} | visual={res['visual_changed']} | shape={res['shape_changed']} | "
        f"owner={res['owner_changed']} | palette={res['palette_changed']} | area={btxt} | "
        f"objs={objs} | undo={res['undo_depth']}"
    )
    layers = ops.layers_text(after) if ops.core_supports_layers() else None
    if layers is not None:
        summary += f' | layers={layers}'
    content: list[dict[str, Any]] = [_text(summary)]

    _append_preview(content, after, previews, preview_mode, preview_region)
    files = previews['files']
    if preview_mode != 'none' and include_compare and files.get('compare') and Path(files['compare']).is_file():
        content.append(_image(Path(files['compare']).read_bytes()))
    if preview_mode != 'none' and include_focus and files.get('focus') and Path(files['focus']).is_file():
        content.append(_image(Path(files['focus']).read_bytes()))

    return {'content': content, 'isError': False}


def _handle_meta(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    design_patch = args.get('design')
    obj_op = args.get('obj_op')
    core.check(design_patch is not None or obj_op is not None, 'Provide design and/or obj_op')

    def _mut(doc: dict[str, Any]) -> None:
        if design_patch:
            d = doc['design']
            for key in ('goal', 'stage', 'composition'):
                if key in design_patch and design_patch[key] is not None:
                    d[key] = design_patch[key]
            for key in ('must_keep', 'features', 'relations', 'todo'):
                if key in design_patch and design_patch[key] is not None:
                    d[key] = list(design_patch[key])
            if 'lock_shape' in design_patch and design_patch['lock_shape'] is not None:
                doc['state']['locked'] = bool(design_patch['lock_shape'])
        if obj_op:
            act = obj_op['action']
            oid = obj_op['id']
            if act == 'set':
                core.upsert_object(
                    doc, oid,
                    name=obj_op.get('name'),
                    parent=obj_op['parent'] if 'parent' in obj_op else ...,
                    kind=obj_op.get('kind'),
                    role=obj_op.get('role'),
                    z=obj_op['z'] if 'z' in obj_op else ...,
                    notes=obj_op.get('notes'),
                )
            elif act == 'rename':
                core.rename_object(doc, oid, obj_op['new_id'])
            elif act == 'delete':
                core.delete_object(doc, oid, erase_pixels=bool(obj_op.get('erase', False)))
            elif act in ('lock', 'unlock'):
                core.check(oid in doc['objects'], f'Unknown object {oid!r}')
                doc['objects'][oid]['locked'] = (act == 'lock')
            elif act == 'move':
                core.move_object(
                    doc, oid, int(obj_op['dx']), int(obj_op['dy']),
                    include_children=bool(obj_op.get('tree', False)),
                )

    res, before, after = core.commit_mutation(canvas_path, _mut, summary='mcp_meta')
    content: list[dict[str, Any]] = []
    if not res['committed']:
        content.append(_text(f"No changes; revision unchanged (r{res['rev']})."))
        return {'content': content, 'isError': False}

    _workbench_emit('update', canvas_path, after)
    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)
    content.append(_text(f"Updated r{res['rev']} (visual={res['visual_changed']}, owner={res['owner_changed']})\n{_compact_status_text(after, res['undo_depth'])}"))
    if res['visual_changed'] > 0 and previews['files'].get('checker'):
        content.append(_image(Path(previews['files']['checker']).read_bytes()))
    return {'content': content, 'isError': False}


def _handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    doc = core.load_canvas(canvas_path)
    mode = args.get('mode', 'status')

    if mode == 'status':
        hist = core.load_history(canvas_path, doc['state']['rev'])
        st = core.canvas_status(doc, undo_depth=len(hist))
        return {'content': [_text(json.dumps(st, ensure_ascii=False, indent=2))], 'isError': False}

    if mode == 'layers':
        layers = ops.layers_text(doc)
        core.check(layers is not None, 'Current pixelpad_core does not provide layer_summaries')
        return {'content': [_text(f"r{doc['state']['rev']} | layers(bottom->top): {layers}")], 'isError': False}

    if mode == 'ids':
        ids = args.get('ids')
        core.check(bool(ids), 'ids is required for mode="ids"')
        rows = core.query_cells(doc, str(ids))
        lines = [
            f"{r['id']}: x={r['x']} y={r['y']} index={r['index']} {r['color']}" + (f" obj={r['obj']}" if r['obj'] else '')
            for r in rows
        ]
        return {'content': [_text('\n'.join(lines))], 'isError': False}

    if mode == 'obj':
        oid = args.get('obj')
        core.check(bool(oid), 'obj is required for mode="obj"')
        stats = core.derive_object_stats(doc)
        core.check(oid in stats, f'Unknown object {oid!r}')
        return {'content': [_text(json.dumps(stats[oid], ensure_ascii=False, indent=2))], 'isError': False}

    if mode == 'history':
        hist = core.load_history(canvas_path, doc['state']['rev'])
        lines = [f"{canvas_path} | rev=r{doc['state']['rev']} | undo_depth={len(hist)}"]
        for i, item in enumerate(reversed(hist), 1):
            lines.append(f"  -{i}: prev_rev=r{item['rev']} | {item.get('summary', 'edit')}")
        return {'content': [_text('\n'.join(lines))], 'isError': False}

    if mode == 'diff':
        against_path = _rooted_path(args.get('against'), 'against')
        other = core.load_canvas(against_path)
        diff = core.compute_diff(other, doc)
        return {'content': [_text(json.dumps(diff, ensure_ascii=False, indent=2))], 'isError': False}

    raise ValueError(f'Unknown inspect mode: {mode!r}')


def _handle_view(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    doc = core.load_canvas(canvas_path)
    mode = args.get('mode', 'checker')

    if mode == 'compare':
        against_path = _rooted_path(args.get('against'), 'against') if args.get('against') else None
        if against_path is not None:
            prev_doc = core.load_canvas(against_path)
            labels = (against_path.stem, canvas_path.stem)
        else:
            prev_doc = core.previous_snapshot_doc(canvas_path, doc)
            labels = (f"Prev (r{prev_doc['state']['rev']})", f"Current (r{doc['state']['rev']})")
        img = render.render_compare_image(
            prev_doc, doc, scale=args.get('scale'), background=args.get('bg'),
            include_diff=bool(args.get('diff', False)), labels=labels,
        )
    else:
        region = tuple(args['region']) if args.get('region') else None
        if args.get('obj'):
            core.check(region is None, 'Pass either obj or region, not both')
            region = core.object_focus_region(doc, str(args['obj']), padding=int(args.get('pad', 2)))
        img = render.render_image(
            doc,
            mode=mode,
            background=args.get('bg'),
            scale=args.get('scale'),
            region=region,
            allow_large_numbered=bool(args.get('full', False)),
        )

    png_bytes = render.image_to_png_bytes(img)
    return {
        'content': [
            _text(f"View {mode} of {canvas_path.name} (r{doc['state']['rev']}, {img.width}x{img.height} px)"),
            _image(png_bytes),
        ],
        'isError': False,
    }


def _handle_undo(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    steps = args.get('steps', 1)
    core.check(type(steps) is int and steps >= 1, 'steps must be a positive integer')
    preview_mode = _preview_mode(args)
    res, before, after = core.undo_canvas(canvas_path, steps=steps)
    _workbench_emit('update', canvas_path, after)
    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)

    summary = (
        f"Undone {res['steps_undone']} | rev=r{res['rev']} | visual={res['visual_changed']} | "
        f"owner={res['owner_changed']} | undo={res['undo_depth']}"
    )
    content: list[dict[str, Any]] = [_text(summary)]
    if preview_mode != 'none':
        key = 'clean' if preview_mode == 'clean' else 'checker'
        if previews['files'].get(key) and Path(previews['files'][key]).is_file():
            content.append(_image(Path(previews['files'][key]).read_bytes()))
        elif previews['error']:
            content.append(_text(f"[preview failed, stale cleared: {previews['error']}]"))
    return {'content': content, 'isError': False}


def _handle_export(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = _canvas_arg(args)
    doc = core.load_canvas(canvas_path)
    if args.get('scale') is not None:
        core.check(type(args['scale']) is int, 'scale must be an integer')
    eff_scale = args['scale'] if args.get('scale') is not None else render.smart_export_scale(doc['width'], doc['height'])
    core.check(eff_scale > 1, 'Export scale must be > 1')
    bg = args.get('bg')

    written: list[str] = []
    p_scaled = canvas_path.with_name(f'{canvas_path.stem}-{eff_scale}x.png')
    w, h = render.save_png_atomic(render.render_image(doc, mode='clean', background=bg, scale=eff_scale), p_scaled)
    written.append(f'{p_scaled} ({w}x{h})')

    p_native = canvas_path.with_suffix('.png')
    w, h = render.save_png_atomic(render.render_image(doc, mode='native', background=bg), p_native)
    written.append(f'{p_native} ({w}x{h})')

    if args.get('checker'):
        p_chk = canvas_path.with_name(f'{canvas_path.stem}-checker.png')
        w, h = render.save_png_atomic(render.render_image(doc, mode='checker', scale=eff_scale), p_chk)
        written.append(f'{p_chk} ({w}x{h})')

    if args.get('numbered'):
        p_num = canvas_path.with_name(f'{canvas_path.stem}-numbered.png')
        w, h = render.save_png_atomic(
            render.render_image(doc, mode='numbered', background=bg, scale=1, allow_large_numbered=bool(args.get('full', False))),
            p_num,
        )
        written.append(f'{p_num} ({w}x{h})')

    return {'content': [_text('Exported:\n' + '\n'.join(written))], 'isError': False}


HANDLERS = {
    'pixelpad_open': _handle_open,
    'pixelpad_paint': _handle_paint,
    'pixelpad_meta': _handle_meta,
    'pixelpad_inspect': _handle_inspect,
    'pixelpad_view': _handle_view,
    'pixelpad_undo': _handle_undo,
    'pixelpad_export': _handle_export,
}


def dispatch_request(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get('method')
    msg_id = message.get('id')
    params = message.get('params') or {}

    if msg_id is None:
        return None

    try:
        if method == 'initialize':
            requested = params.get('protocolVersion')
            protocol = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            return {
                'jsonrpc': '2.0',
                'id': msg_id,
                'result': {
                    'protocolVersion': protocol,
                    'capabilities': {'tools': {}},
                    'serverInfo': {'name': SERVER_NAME, 'version': SERVER_VERSION},
                },
            }

        if method == 'ping':
            return {'jsonrpc': '2.0', 'id': msg_id, 'result': {}}

        if method == 'tools/list':
            return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'tools': TOOLS}}

        if method == 'tools/call':
            tool_name = params.get('name')
            tool_args = params.get('arguments') or {}
            if tool_name not in HANDLERS:
                return {
                    'jsonrpc': '2.0',
                    'id': msg_id,
                    'result': {'content': [_text(f'Unknown tool: {tool_name}')], 'isError': True},
                }
            try:
                result = HANDLERS[tool_name](tool_args)
            except Exception as error:
                result = {'content': [_text(f'pixelpad error: {error}')], 'isError': True}
            return {'jsonrpc': '2.0', 'id': msg_id, 'result': result}

        return {
            'jsonrpc': '2.0',
            'id': msg_id,
            'error': {'code': -32601, 'message': f'Method not found: {method}'},
        }
    except Exception as error:
        return {
            'jsonrpc': '2.0',
            'id': msg_id,
            'error': {'code': -32603, 'message': str(error)},
        }


def run_stdio_server() -> None:
    if hasattr(sys.stdin, 'reconfigure'):
        sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    _workbench_start()

    while True:
        raw_line = sys.stdin.readline()
        if not raw_line:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            sys.stderr.write(f'[pixelpad-mcp] invalid JSON: {error}\n')
            sys.stderr.flush()
            continue

        response = dispatch_request(message)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    run_stdio_server()
