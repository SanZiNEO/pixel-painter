"""Optional zero-dependency local stdio MCP server for PixelPad v2 (pixelpad/2).

Shares 100% of canvas, semantic object, history, and rendering logic with
pixelpad_core.py and pixelpad_render.py. Speaks JSON-RPC 2.0 over stdio
(newline-delimited JSON) and returns native MCP ImageContent blocks so
image-capable hosts receive updated previews directly after edits.

Never binds any network port. All diagnostic logs go to stderr.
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
import pixelpad_render as render

SERVER_NAME = 'pixelpad'
SERVER_VERSION = '2.0.0'
SUPPORTED_PROTOCOLS = ('2025-03-26', '2024-11-05')


TOOLS: list[dict[str, Any]] = [
    {
        'name': 'pixelpad_open',
        'description': (
            'Create a new pixelpad/2 canvas (action="create"), branch an existing canvas '
            '(action="branch"), or open an existing canvas (action="open") to recover its '
            'design brief, semantic object tree, palette, and compact PNG preview.'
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
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
            },
            'required': ['canvas'],
        },
    },
    {
        'name': 'pixelpad_paint',
        'description': (
            'Apply one or more unified PixelPad strokes (colors, obj, px, fill, erase, replace, '
            'assign, move, rect, row, col) as a single atomic undoable edit, refresh previews, '
            'and return a concise diff summary plus one compact unnumbered PNG as ImageContent.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string', 'description': 'Path to .json canvas'},
                'strokes': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'Stroke lines, e.g. ["obj leaf_1 parent=toppings", "row 12 20 3*5", "replace obj:leaf_1 3 4"]',
                },
                'obj': {'type': 'string', 'description': 'Optional active semantic object ID to tag painted opaque cells'},
                'dry_run': {'type': 'boolean', 'default': False},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
                'include_compare': {'type': 'boolean', 'default': False},
                'include_focus': {'type': 'boolean', 'default': False},
            },
            'required': ['canvas', 'strokes'],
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
            'specific cell IDs (mode="ids"), one object (mode="obj"), undo history (mode="history"), '
            'or diff against another canvas (mode="diff").'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'mode': {'type': 'string', 'enum': ['status', 'ids', 'obj', 'history', 'diff'], 'default': 'status'},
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
        'description': 'Atomically undo N edits (restoring pixels, palette, semantic objects, design, and locks) and return the updated PNG.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'canvas': {'type': 'string'},
                'steps': {'type': 'integer', 'default': 1, 'minimum': 1},
                'preview_mode': {'type': 'string', 'enum': ['checker', 'clean'], 'default': 'checker'},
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


def _render_block(doc: dict[str, Any], preview_mode: str = 'checker') -> tuple[dict[str, Any] | None, str | None]:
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
    canvas_path = Path(args['canvas'])
    preview_mode = args.get('preview_mode', 'checker')

    if action == 'create':
        doc = core.create_canvas(
            args.get('size', '16x16'),
            args.get('palette'),
            goal=args.get('goal', ''),
            stage=args.get('stage', 'foundation'),
        )
        core.save_canvas(canvas_path, doc, create=True)
        prev = render.refresh_work_previews(canvas_path, doc, enabled=True)
        summary = f"Created {canvas_path}\n{_compact_status_text(doc, 0)}"
        target = doc
    elif action == 'branch':
        dest_raw = args.get('destination')
        core.check(bool(dest_raw), 'destination is required for action="branch"')
        dest_path = Path(dest_raw)
        src = core.load_canvas(canvas_path)
        copy_doc = core.clone_canvas(src, lock_shape=args.get('lock_shape'), stage=args.get('stage'))
        core.save_canvas(dest_path, copy_doc, create=True)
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
    canvas_path = Path(args['canvas'])
    raw_strokes = args.get('strokes')
    core.check(isinstance(raw_strokes, list) and len(raw_strokes) > 0, 'strokes must be a non-empty list of strings')
    parsed = [core.parse_stroke_line(str(line)) for line in raw_strokes]
    dry_run = bool(args.get('dry_run', False))
    preview_mode = args.get('preview_mode', 'checker')

    res, before, after = core.commit_strokes(
        canvas_path,
        parsed,
        default_obj=args.get('obj'),
        dry_run=dry_run,
        summary=f"mcp_paint({sum(1 for s in parsed if s)} ops)",
    )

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

    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)
    bbox = res['bbox']
    btxt = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
    objs = ','.join(res['touched_objects']) or '-'
    summary = (
        f"Committed r{res['rev']} | visual={res['visual_changed']} | shape={res['shape_changed']} | "
        f"owner={res['owner_changed']} | palette={res['palette_changed']} | area={btxt} | "
        f"objs={objs} | undo={res['undo_depth']}"
    )
    content: list[dict[str, Any]] = [_text(summary)]

    files = previews['files']
    primary_key = 'clean' if preview_mode == 'clean' else 'checker'
    if files.get(primary_key) and Path(files[primary_key]).is_file():
        content.append(_image(Path(files[primary_key]).read_bytes()))
    elif previews['error']:
        content.append(_text(f"[preview failed, stale cleared: {previews['error']}]"))

    if args.get('include_compare') and files.get('compare') and Path(files['compare']).is_file():
        content.append(_image(Path(files['compare']).read_bytes()))
    if args.get('include_focus') and files.get('focus') and Path(files['focus']).is_file():
        content.append(_image(Path(files['focus']).read_bytes()))

    return {'content': content, 'isError': False}


def _handle_meta(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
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

    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)
    content.append(_text(f"Updated r{res['rev']} (visual={res['visual_changed']}, owner={res['owner_changed']})\n{_compact_status_text(after, res['undo_depth'])}"))
    if res['visual_changed'] > 0 and previews['files'].get('checker'):
        content.append(_image(Path(previews['files']['checker']).read_bytes()))
    return {'content': content, 'isError': False}


def _handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    doc = core.load_canvas(canvas_path)
    mode = args.get('mode', 'status')

    if mode == 'status':
        hist = core.load_history(canvas_path, doc['state']['rev'])
        st = core.canvas_status(doc, undo_depth=len(hist))
        return {'content': [_text(json.dumps(st, ensure_ascii=False, indent=2))], 'isError': False}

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
        against = args.get('against')
        core.check(bool(against), 'against is required for mode="diff"')
        other = core.load_canvas(Path(against))
        diff = core.compute_diff(other, doc)
        return {'content': [_text(json.dumps(diff, ensure_ascii=False, indent=2))], 'isError': False}

    raise ValueError(f'Unknown inspect mode: {mode!r}')


def _handle_view(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    doc = core.load_canvas(canvas_path)
    mode = args.get('mode', 'checker')

    if mode == 'compare':
        if args.get('against'):
            prev_doc = core.load_canvas(Path(args['against']))
            labels = (Path(args['against']).stem, canvas_path.stem)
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
    canvas_path = Path(args['canvas'])
    steps = int(args.get('steps', 1))
    preview_mode = args.get('preview_mode', 'checker')
    res, before, after = core.undo_canvas(canvas_path, steps=steps)
    previews = render.refresh_work_previews(canvas_path, after, previous_doc=before, diff=res, enabled=True)

    summary = (
        f"Undone {res['steps_undone']} | rev=r{res['rev']} | visual={res['visual_changed']} | "
        f"owner={res['owner_changed']} | undo={res['undo_depth']}"
    )
    content: list[dict[str, Any]] = [_text(summary)]
    key = 'clean' if preview_mode == 'clean' else 'checker'
    if previews['files'].get(key) and Path(previews['files'][key]).is_file():
        content.append(_image(Path(previews['files'][key]).read_bytes()))
    elif previews['error']:
        content.append(_text(f"[preview failed, stale cleared: {previews['error']}]"))
    return {'content': content, 'isError': False}


def _handle_export(args: dict[str, Any]) -> dict[str, Any]:
    canvas_path = Path(args['canvas'])
    doc = core.load_canvas(canvas_path)
    eff_scale = int(args['scale']) if args.get('scale') is not None else render.smart_export_scale(doc['width'], doc['height'])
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
