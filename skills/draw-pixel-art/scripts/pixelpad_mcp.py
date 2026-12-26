"""Optional minimal stdio MCP server for PixelPad (zero third-party MCP SDK required).

Shares all canvas, edit, versioning, and rendering logic with pixelpad_core.py.
Speaks JSON-RPC 2.0 over stdio (newline-delimited JSON messages) and returns
native MCP ImageContent blocks so image-capable hosts can show updated canvas
renders directly to the model after each edit.

Never opens network ports. All diagnostic logs go to stderr.
Requires Python 3.10+; PNG image return requires Pillow 10.1+.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pixelpad_core as core

SERVER_NAME = 'pixelpad'
SERVER_VERSION = '2.0.0'
SUPPORTED_PROTOCOLS = ('2025-03-26', '2024-11-05')


TOOLS: list[dict[str, Any]] = [
    {
        'name': 'pixelpad_open',
        'description': (
            'Create a new PixelPad JSON canvas (action="new"), fork/checkpoint an existing canvas '
            '(action="fork" or "checkpoint"), or open an existing canvas (action="open"). '
            'Returns a concise text summary and a compact unnumbered PNG preview.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['open', 'new', 'fork', 'checkpoint'], 'default': 'open'},
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'destination': {'type': 'string', 'description': 'Destination .json path for fork/checkpoint'},
                'size': {'type': 'string', 'default': '16x16', 'description': 'WIDTHxHEIGHT (1..128) for action="new"'},
                'palette': {'type': 'string', 'description': 'Initial palette e.g. "1=#C13436;2=#FBB244"'},
                'lock_shape': {'type': 'boolean', 'default': False},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_paint',
        'description': (
            'Apply one or more PixelPad strokes (fill, px, row, col, rect, colors) as a single atomic '
            'undoable edit, automatically refresh workspace previews, and return a concise summary plus '
            'one compact unnumbered PNG preview as ImageContent.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'strokes': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'List of stroke commands, e.g. ["row 5 3 1 2*4 3", "fill 84~85 3"]',
                },
                'dry_run': {'type': 'boolean', 'default': False},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
                'include_compare': {'type': 'boolean', 'default': False, 'description': 'Also attach before/after compare image'},
                'include_focus': {'type': 'boolean', 'default': False, 'description': 'Also attach zoomed numbered focus region when localized'},
            },
            'required': ['canvas', 'strokes'],
        },
    },
    {
        'name': 'pixelpad_inspect',
        'description': (
            'Text-only inspection of canvas metadata/palette (mode="info"), specific cell IDs '
            '(mode="get"), undo stack (mode="history"), or diff against another canvas (mode="diff").'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'mode': {'type': 'string', 'enum': ['info', 'get', 'history', 'diff'], 'default': 'info'},
                'ids': {'type': 'string', 'description': 'Cell ID selector for mode="get", e.g. "119~121,136"'},
                'against': {'type': 'string', 'description': 'Second .json canvas path for mode="diff"'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_view',
        'description': (
            'Render an on-demand inspection view (clean, native, checker, gray, silhouette, numbered, '
            'grid, bg-pair, tile3x3, compare_prev) without modifying the canvas, returning ImageContent.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'mode': {
                    'type': 'string',
                    'enum': ['checker', 'clean', 'native', 'gray', 'silhouette', 'numbered', 'grid', 'bg-pair', 'tile3x3', 'compare_prev'],
                    'default': 'checker',
                },
                'region': {
                    'type': 'array',
                    'items': {'type': 'integer'},
                    'minItems': 4,
                    'maxItems': 4,
                    'description': '[X, Y, WIDTH, HEIGHT] 1-based crop; cell IDs remain global',
                },
                'bg': {'type': 'string', 'description': 'Optional #RRGGBB background'},
                'scale': {'type': 'integer', 'description': 'Optional integer scale'},
                'full': {'type': 'boolean', 'default': False, 'description': 'Allow full numbered map on canvases >32x32'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_undo',
        'description': 'Undo one or more edits on the canvas and return the updated PNG preview.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'steps': {'type': 'integer', 'default': 1, 'minimum': 1},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_export',
        'description': 'Export formal deliverable PNGs (1x native, clean scaled, optional checker/numbered) beside the canvas.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to the .json canvas'},
                'scale': {'type': 'integer', 'description': 'Optional integer preview scale (>1)'},
                'bg': {'type': 'string', 'description': 'Optional #RRGGBB background'},
                'checker': {'type': 'boolean', 'default': False},
                'numbered': {'type': 'boolean', 'default': False},
                'full': {'type': 'boolean', 'default': False},
            },
            'required': ['canvas'],
        },
    },
]


def _image_block(png_bytes: bytes) -> dict[str, Any]:
    return {
        'type': 'image',
        'data': base64.b64encode(png_bytes).decode('ascii'),
        'mimeType': 'image/png',
    }


def _text_block(text: str) -> dict[str, Any]:
    return {'type': 'text', 'text': text}


def _render_preview_block(board: dict[str, Any], preview_mode: str = 'checker') -> tuple[dict[str, Any] | None, str | None]:
    try:
        scale = core.smart_work_scale(board['w'], board['h'])
        mode = 'plain' if preview_mode == 'clean' else 'checker'
        img = core.render_image(board, scale=scale, mode=mode)
        return _image_block(core.image_to_png_bytes(img)), None
    except Exception as error:
        return None, str(error)


def _handle_open(args: dict[str, Any]) -> dict[str, Any]:
    action = args.get('action', 'open')
    canvas_path = Path(args['canvas'])
    preview_mode = args.get('preview_mode', 'checker')

    if action == 'new':
        board = core.new_canvas(args.get('size', '16x16'), args.get('palette'))
        core.save_canvas(canvas_path, board, create=True)
        prev = core.refresh_work_previews(canvas_path, board, enabled=True)
        summary = f"Created {canvas_path} ({board['w']}x{board['h']}, r0)."
        target_board = board
    elif action in ('fork', 'checkpoint'):
        dest_raw = args.get('destination')
        core.check(bool(dest_raw), f'destination is required for action={action!r}')
        dest_path = Path(dest_raw)
        src = core.load_canvas(canvas_path)
        copy = core.clone_board(src, lock_shape=bool(args.get('lock_shape', False)))
        core.save_canvas(dest_path, copy, create=True)
        prev = core.refresh_work_previews(dest_path, copy, enabled=True)
        summary = f"{action.capitalize()} {canvas_path} -> {dest_path} ({copy['w']}x{copy['h']}, locked={copy['locked']})."
        target_board = copy
    else:
        target_board = core.load_canvas(canvas_path)
        info = core.canvas_info(target_board)
        prev = {'files': {}, 'error': None}
        summary = (
            f"Opened {canvas_path} ({info['w']}x{info['h']}, r{info['rev']}, "
            f"locked={info['locked']}, opaque={info['opaque_cells']}, used_colors={info['used_colors']})."
        )

    content: list[dict[str, Any]] = [_text_block(summary)]
    img_block, err = _render_preview_block(target_board, preview_mode)
    if img_block:
        content.append(img_block)
    elif err or prev.get('error'):
        content.append(_text_block(f"[preview unavailable: {err or prev.get('error')}]"))
    return {'content': content, 'isError': False}


def _handle_paint(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    raw_strokes = args.get('strokes')
    core.check(isinstance(raw_strokes, list) and len(raw_strokes) > 0, 'strokes must be a non-empty list of strings')
    parsed = [core.parse_stroke_line(str(line)) for line in raw_strokes]
    dry_run = bool(args.get('dry_run', False))
    preview_mode = args.get('preview_mode', 'checker')

    res = core.commit_strokes(
        canvas_path,
        parsed,
        dry_run=dry_run,
        auto_preview=True,
        summary=f"mcp_paint({sum(1 for s in parsed if s)} ops)",
    )

    if dry_run:
        summary = (
            f"Dry run (r{res['rev']}): would change {res['visual_changed']} visual cells "
            f"({res['index_changed']} index cells), palette_changed={res['palette_changed']}."
        )
        return {'content': [_text_block(summary)], 'isError': False}

    if not res['committed']:
        summary = f"No changes; revision unchanged (r{res['rev']})."
        return {'content': [_text_block(summary)], 'isError': False}

    bbox = res['bbox']
    bbox_text = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
    summary = (
        f"Committed r{res['rev']} | visual_changed={res['visual_changed']} | "
        f"shape_changed={res['shape_changed']} | palette_changed={res['palette_changed']} | "
        f"area={bbox_text} | undo={res['undo_depth']}"
    )
    content: list[dict[str, Any]] = [_text_block(summary)]

    previews = res.get('previews') or {}
    primary_key = 'clean' if preview_mode == 'clean' else 'checker'
    primary_path = previews.get(primary_key)
    if primary_path and Path(primary_path).is_file():
        content.append(_image_block(Path(primary_path).read_bytes()))
    elif res.get('preview_error'):
        content.append(_text_block(f"[preview failed, stale cleared: {res['preview_error']}]"))

    if args.get('include_compare') and previews.get('compare') and Path(previews['compare']).is_file():
        content.append(_image_block(Path(previews['compare']).read_bytes()))
    if args.get('include_focus') and previews.get('focus') and Path(previews['focus']).is_file():
        content.append(_image_block(Path(previews['focus']).read_bytes()))

    return {'content': content, 'isError': False}


def _handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    mode = args.get('mode', 'info')
    board = core.load_canvas(canvas_path)

    if mode == 'info':
        info = core.canvas_info(board)
        lines = [
            f"{info['w']}x{info['h']} | rev=r{info['rev']} | locked={info['locked']} | "
            f"undo={info['undo_depth']} | opaque={info['opaque_cells']}/{info['total_cells']} | "
            f"used_colors={info['used_colors']}"
        ]
        for entry in info['palette']:
            lines.append(f"{entry['i']:3} {entry['v']:<11} {entry['count']:5} px")
        return {'content': [_text_block('\n'.join(lines))], 'isError': False}

    if mode == 'get':
        ids = args.get('ids')
        core.check(bool(ids), 'ids is required for mode="get"')
        rows = core.query_cells(board, str(ids))
        lines = [f"{r['id']}: x={r['x']} y={r['y']} index={r['index']} {r['color']}" for r in rows]
        return {'content': [_text_block('\n'.join(lines))], 'isError': False}

    if mode == 'history':
        entries = core.history_entries(board)
        lines = [f"{canvas_path} | rev=r{board.get('rev', 0)} | undo_depth={len(entries)}"]
        for item in entries:
            lines.append(
                f"  -{item['steps_back']}: prev_rev=r{item['prev_rev']} | "
                f"visual_changed={item['visual_changed']} | {item['summary']}"
            )
        return {'content': [_text_block('\n'.join(lines))], 'isError': False}

    if mode == 'diff':
        against = args.get('against')
        core.check(bool(against), 'against is required for mode="diff"')
        other = core.load_canvas(Path(against))
        diff = core.compute_diff(other, board)
        bbox = diff['bbox']
        bbox_text = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
        text = (
            f"Diff {Path(against).name} -> {canvas_path.name}: "
            f"visual_changed={diff['visual_changed']} | index_changed={diff['index_changed']} | "
            f"shape_changed={diff['shape_changed']} | palette_changed={diff['palette_changed']} | area={bbox_text}"
        )
        return {'content': [_text_block(text)], 'isError': False}

    raise ValueError(f'Unknown inspect mode: {mode!r}')


def _handle_view(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    board = core.load_canvas(canvas_path)
    mode = args.get('mode', 'checker')
    region = tuple(args['region']) if args.get('region') else None
    bg = args.get('bg')
    scale_arg = args.get('scale')
    allow_full = bool(args.get('full', False))

    if mode == 'compare_prev':
        prev_board = core.reconstruct_previous_board(board, steps=1)
        img = core.render_compare_image(
            prev_board,
            board,
            scale=scale_arg,
            background=bg,
            include_diff=True,
            labels=('Previous', f"Current (r{board.get('rev', 0)})"),
        )
    elif mode == 'tile3x3':
        eff_scale = scale_arg or max(1, min(8, 384 // (max(board['w'], board['h']) * 3) or 1))
        render_mode = 'plain' if bg else 'checker'
        img = core.render_image(board, background=bg, scale=eff_scale, mode=render_mode, region=region, tile=3)
    elif mode == 'native':
        img = core.render_image(board, background=bg, scale=1, mode='plain', region=region)
    elif mode == 'numbered':
        img = core.render_image(
            board,
            background=bg,
            scale=1,
            mode='numbered',
            region=region,
            allow_large_numbered=allow_full,
        )
    else:
        eff_mode = 'plain' if mode == 'clean' else mode
        eff_scale = scale_arg or (1 if eff_mode == 'bg-pair' else core.smart_work_scale(board['w'], board['h']))
        img = core.render_image(board, background=bg, scale=eff_scale, mode=eff_mode, region=region)

    png_bytes = core.image_to_png_bytes(img)
    summary = f"View {mode} of {canvas_path.name} (r{board.get('rev', 0)}, {img.width}x{img.height} px)"
    return {'content': [_text_block(summary), _image_block(png_bytes)], 'isError': False}


def _handle_undo(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    steps = int(args.get('steps', 1))
    preview_mode = args.get('preview_mode', 'checker')
    res = core.undo_canvas(canvas_path, steps=steps, auto_preview=True)

    summary = (
        f"Undone {res['steps_undone']} step(s) | rev=r{res['rev']} | "
        f"visual_changed={res['visual_changed']} | undo_left={res['undo_depth']}"
    )
    content: list[dict[str, Any]] = [_text_block(summary)]
    previews = res.get('previews') or {}
    key = 'clean' if preview_mode == 'clean' else 'checker'
    if previews.get(key) and Path(previews[key]).is_file():
        content.append(_image_block(Path(previews[key]).read_bytes()))
    elif res.get('preview_error'):
        content.append(_text_block(f"[preview failed, stale cleared: {res['preview_error']}]"))
    return {'content': content, 'isError': False}


def _handle_export(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    board = core.load_canvas(canvas_path)
    scale_arg = args.get('scale')
    eff_scale = int(scale_arg) if scale_arg is not None else core.smart_export_scale(board['w'], board['h'])
    core.check(eff_scale > 1, 'Export scale must be > 1')
    bg = args.get('bg')

    written: list[str] = []
    p_scaled = canvas_path.with_name(f'{canvas_path.stem}-{eff_scale}x.png')
    w, h = core.save_png_atomic(core.render_image(board, background=bg, scale=eff_scale, mode='plain'), p_scaled)
    written.append(f'{p_scaled} ({w}x{h})')

    p_native = canvas_path.with_suffix('.png')
    w, h = core.save_png_atomic(core.render_image(board, background=bg, scale=1, mode='plain'), p_native)
    written.append(f'{p_native} ({w}x{h})')

    if args.get('checker'):
        p_checker = canvas_path.with_name(f'{canvas_path.stem}-checker.png')
        w, h = core.save_png_atomic(core.render_image(board, scale=eff_scale, mode='checker'), p_checker)
        written.append(f'{p_checker} ({w}x{h})')

    if args.get('numbered'):
        p_num = canvas_path.with_name(f'{canvas_path.stem}-numbered.png')
        w, h = core.save_png_atomic(
            core.render_image(
                board,
                background=bg,
                scale=1,
                mode='numbered',
                allow_large_numbered=bool(args.get('full', False)),
            ),
            p_num,
        )
        written.append(f'{p_num} ({w}x{h})')

    return {'content': [_text_block('Exported:\n' + '\n'.join(written))], 'isError': False}


HANDLERS = {
    'pixelpad_open': _handle_open,
    'pixelpad_paint': _handle_paint,
    'pixelpad_inspect': _handle_inspect,
    'pixelpad_view': _handle_view,
    'pixelpad_undo': _handle_undo,
    'pixelpad_export': _handle_export,
}


def dispatch_request(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get('method')
    msg_id = message.get('id')
    params = message.get('params') or {}

    # Notifications have no id and expect no response.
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
                    'result': {
                        'content': [_text_block(f'Unknown tool: {tool_name}')],
                        'isError': True,
                    },
                }
            try:
                result = HANDLERS[tool_name](tool_args)
            except Exception as error:
                result = {
                    'content': [_text_block(f'pixelpad error: {error}')],
                    'isError': True,
                }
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

    for raw_line in sys.stdin:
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
