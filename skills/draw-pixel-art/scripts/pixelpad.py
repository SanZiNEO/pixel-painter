"""PixelPad CLI for semantic pixel-art canvases (pixelpad/2 flat or pixelpad/3 layered).

Commands:
  create   Create a new pixelpad/2 (simple) or pixelpad/3 (--layers) canvas
  paint    Apply one or more atomic strokes (--do / --file / stdin -)
  obj      Manage semantic objects (set, rename, delete, lock, unlock, move, list, info)
  design   Inspect or update persistent design memory (goal, stage, must-keep, relations, todo)
  inspect  Low-token text inspection (status, cell IDs, object details, history, diff)
  view     Render an on-demand visual inspection view (clean, checker, numbered, semantic, tile3x3, ...)
  undo     Atomically roll back N edits (pixels + palette + objects + design + lock)
  branch   Create an independent clean copy (--lock-shape, --stage, --export)
  export   Write formal deliverable PNGs beside the canvas
  board    Build a modular human-review stage sheet from real existing canvases
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pixelpad_core as core
import pixelpad_render as render


def _auto_preview_enabled(args: argparse.Namespace) -> bool:
    if getattr(args, 'no_preview', False):
        return False
    env = os.environ.get('PIXELPAD_NO_PREVIEW', '').strip().lower()
    return env not in ('1', 'true', 'yes', 'on')


def _emit_mutation(res: dict[str, Any], previews: dict[str, Any], as_json: bool) -> None:
    payload = {**res, 'previews': previews['files'], 'preview_error': previews['error']}
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
        return

    rev = res['rev']
    if res.get('dry_run'):
        print(
            f"Dry run (r{rev}): would change visual={res['visual_changed']}, "
            f"index={res['index_changed']}, owner={res['owner_changed']}, palette={res['palette_changed']}."
        )
        return
    if not res.get('committed'):
        print(f'No changes; revision unchanged (r{rev}).')
        return

    bbox = res.get('bbox')
    bbox_txt = f'({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}' if bbox else 'none'
    objs = ','.join(res.get('touched_objects') or []) or '-'
    if 'steps_undone' in res:
        print(
            f"Undone {res['steps_undone']} | rev=r{rev} | visual={res['visual_changed']} | "
            f"owner={res['owner_changed']} | area={bbox_txt} | objs={objs} | undo={res['undo_depth']}"
        )
    else:
        print(
            f"Committed r{rev} | visual={res['visual_changed']} | shape={res['shape_changed']} | "
            f"owner={res['owner_changed']} | palette={res['palette_changed']} | "
            f"area={bbox_txt} | objs={objs} | undo={res['undo_depth']}"
        )

    files = previews.get('files') or {}
    if files:
        print('Previews: ' + ' | '.join(f'{k}={v}' for k, v in files.items()))
        primary = files.get('clean') or files.get('checker') or files.get('native')
        if primary:
            print(f'[visual] Inspect updated preview image with your image viewer: {primary}')
    elif previews.get('error'):
        print(f"[warning] Auto-preview failed (stale previews cleared): {previews['error']}")


def _format_status(st: dict[str, Any]) -> str:
    lines = [
        f"{st['width']}x{st['height']} | rev=r{st['rev']} | stage={st['stage']} | "
        f"locked={st['locked']} | undo={st['undo_depth']} | "
        f"opaque={st['opaque_cells']}/{st['total_cells']} (unassigned={st['unassigned_cells']}) | "
        f"used_colors={st['used_colors']}"
    ]
    layers = st.get('layers') or []
    if layers:
        lines.append(f"Active layer: {st.get('active_layer', layers[-1]['id'])}")
        lines.append('Layers (bottom -> top):')
        for layer in layers:
            flags = [] if layer.get('visible', True) else ['hidden']
            if layer.get('locked', False):
                flags.append('LOCKED')
            flag_txt = (' [' + ', '.join(flags) + ']') if flags else ''
            lines.append(
                f"  [{layer.get('index', 0)}] {layer['id']} ({layer.get('name', layer['id'])})"
                f"{flag_txt} px={layer.get('pixel_count', 0)}"
            )
    design = st['design']
    if design.get('goal'):
        lines.append(f"Goal: {design['goal']}")
    if design.get('composition'):
        lines.append(f"Composition: {design['composition']}")
    if design.get('must_keep'):
        lines.append('Must keep: ' + '; '.join(design['must_keep']))
    if design.get('features'):
        lines.append('Features: ' + '; '.join(design['features']))
    if design.get('relations'):
        lines.append('Relations: ' + '; '.join(design['relations']))
    if design.get('todo'):
        lines.append('Todo: ' + '; '.join(design['todo']))

    lines.append('Palette:')
    for entry in st['palette']:
        lines.append(f"  {entry['i']:3} {entry['v']:<11} {entry['count']:5} px")

    if st['objects']:
        lines.append('Objects:')
        for oid in sorted(st['objects'].keys()):
            o = st['objects'][oid]
            bbox = o['tree_bbox'] or o['bbox']
            btxt = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'empty'
            parent = f" parent={o['parent']}" if o['parent'] else ''
            role = f" role={o['role']}" if o['role'] else ''
            ztxt = f" z={o['z']}" if o['z'] is not None else ''
            lock = ' [LOCKED]' if o['locked'] else ''
            cols = ','.join(str(c) for c in (o['tree_colors'] or o['used_colors'])) or '-'
            lines.append(
                f"  {oid} ({o['name']}, {o['kind']}){parent}{role}{ztxt}{lock}: "
                f"px={o['pixel_count']}/{o['tree_pixel_count']} bbox={btxt} colors=[{cols}]"
            )
            if o['notes']:
                lines.append(f"    notes: {o['notes']}")
    return '\n'.join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', dest='as_json', action='store_true', help='Emit machine-readable JSON output')
    subparsers = parser.add_subparsers(dest='command', required=True)

    def add_common(p: argparse.ArgumentParser, *, preview: bool = False) -> argparse.ArgumentParser:
        p.add_argument('--json', dest='as_json', action='store_true', help='Emit JSON output')
        if preview:
            p.add_argument('--no-preview', action='store_true', help='Skip auto-preview PNG generation')
        return p

    # create
    p_create = add_common(subparsers.add_parser('create', help='Create a new pixelpad/2 (simple) or pixelpad/3 (--layers) canvas'), preview=True)
    p_create.add_argument('canvas', type=Path)
    p_create.add_argument('--size', default='16x16', help='WIDTHxHEIGHT (1..128, e.g. 16x16, 64x64, 32x24)')
    p_create.add_argument('--palette', help='"1=#C13436;2=#FBB244"')
    p_create.add_argument('--goal', default='', help='Concise drawing goal stored in design memory')
    p_create.add_argument('--stage', default='foundation', choices=core.VALID_STAGES)
    p_create.add_argument('--layers', '--layered', dest='layers', action='store_true',
                          help='Create a pixelpad/3 canvas with explicit layers (default: simple single layer)')

    # paint
    p_paint = add_common(subparsers.add_parser('paint', help='Apply one or more atomic strokes'), preview=True)
    p_paint.add_argument('canvas', type=Path)
    p_paint.add_argument('--do', dest='inline', nargs='+', help='Inline stroke commands, e.g. --do "row 5 3 1 2*4" "fill 84~85 3"')
    p_paint.add_argument('--file', dest='stroke_file', help='UTF-8 stroke file, or - for stdin')
    p_paint.add_argument('--obj', dest='default_obj', help='Active semantic object ID to tag painted opaque cells')
    p_paint.add_argument('--layer', dest='default_layer', help='Initial active layer ID (layer <id> lines can switch later)')
    p_paint.add_argument('--expected-rev', dest='expected_rev', type=int, default=None,
                         help='Reject the edit if the canvas is no longer at this revision')
    p_paint.add_argument('--dry-run', action='store_true')

    # obj
    p_obj = subparsers.add_parser('obj', help='Manage semantic objects')
    obj_sub = p_obj.add_subparsers(dest='obj_action', required=True)

    p_oset = add_common(obj_sub.add_parser('set', help='Create or update a semantic object'), preview=True)
    p_oset.add_argument('canvas', type=Path)
    p_oset.add_argument('obj_id')
    p_oset.add_argument('--name')
    p_oset.add_argument('--parent', default=...)
    p_oset.add_argument('--kind', choices=core.VALID_KINDS)
    p_oset.add_argument('--role')
    p_oset.add_argument('--z', type=int, default=...)
    p_oset.add_argument('--notes')

    p_oren = add_common(obj_sub.add_parser('rename', help='Rename an object ID'), preview=True)
    p_oren.add_argument('canvas', type=Path)
    p_oren.add_argument('old_id')
    p_oren.add_argument('new_id')

    p_odel = add_common(obj_sub.add_parser('delete', help='Delete an object (optionally erasing its pixels)'), preview=True)
    p_odel.add_argument('canvas', type=Path)
    p_odel.add_argument('obj_id')
    p_odel.add_argument('--erase', action='store_true', help='Also erase owned pixels to transparent')

    for act in ('lock', 'unlock'):
        p_olk = add_common(obj_sub.add_parser(act, help=f'{act.capitalize()} a semantic object'), preview=True)
        p_olk.add_argument('canvas', type=Path)
        p_olk.add_argument('obj_id')

    p_omv = add_common(obj_sub.add_parser('move', help='Shift an object (pixels + ownership) by dx dy'), preview=True)
    p_omv.add_argument('canvas', type=Path)
    p_omv.add_argument('obj_id')
    p_omv.add_argument('--dx', type=int, required=True)
    p_omv.add_argument('--dy', type=int, required=True)
    p_omv.add_argument('--tree', action='store_true', help='Move object together with all child objects')

    p_olst = add_common(obj_sub.add_parser('list', help='List all semantic objects with derived stats'))
    p_olst.add_argument('canvas', type=Path)

    p_oinf = add_common(obj_sub.add_parser('info', help='Inspect one semantic object in detail'))
    p_oinf.add_argument('canvas', type=Path)
    p_oinf.add_argument('obj_id')

    # design
    p_des = add_common(subparsers.add_parser('design', help='Read or update structured design memory'), preview=True)
    p_des.add_argument('canvas', type=Path)
    p_des.add_argument('--goal')
    p_des.add_argument('--stage', choices=core.VALID_STAGES)
    p_des.add_argument('--composition')
    p_des.add_argument('--must-keep', nargs='*')
    p_des.add_argument('--features', nargs='*')
    p_des.add_argument('--relations', nargs='*')
    p_des.add_argument('--todo', nargs='*')
    p_des.add_argument('--lock-shape', dest='lock_shape', action='store_true', default=None)
    p_des.add_argument('--unlock-shape', dest='lock_shape', action='store_false')

    # inspect
    p_ins = add_common(subparsers.add_parser('inspect', help='Low-token text inspection'))
    p_ins.add_argument('canvas', type=Path)
    p_ins.add_argument('--ids', help='Inspect specific global cell IDs, e.g. "119~121,136"')
    p_ins.add_argument('--obj', help='Inspect one semantic object')
    p_ins.add_argument('--history', action='store_true', help='Show undo history')
    p_ins.add_argument('--diff', type=Path, help='Diff against another pixelpad/2 JSON canvas')

    # view
    p_view = add_common(subparsers.add_parser('view', help='Render an on-demand visual inspection view'))
    p_view.add_argument('canvas', type=Path)
    p_view.add_argument('output', type=Path)
    p_view.add_argument(
        '--mode',
        default='checker',
        choices=('clean', 'native', 'checker', 'gray', 'silhouette', 'numbered', 'grid', 'bg-pair', 'tile3x3', 'semantic', 'compare'),
    )
    p_view.add_argument('--obj', help='Auto-crop view around semantic object with padding (2 cells default)')
    p_view.add_argument('--pad', type=int, default=2, help='Padding cells around --obj crop')
    p_view.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'))
    p_view.add_argument('--against', type=Path, help='For --mode compare: earlier/other JSON (default: previous undo)')
    p_view.add_argument('--diff', action='store_true', help='For --mode compare: add third diff highlight panel')
    p_view.add_argument('--scale', type=int, default=None)
    p_view.add_argument('--bg', help='"#RRGGBB"')
    p_view.add_argument('--tile-seam', action='store_true', help='Mark tile borders in tile3x3 mode')
    p_view.add_argument('--full', action='store_true', help='Allow full numbered map on canvases >32x32')

    # undo
    p_undo = add_common(subparsers.add_parser('undo', help='Atomically undo N edits'), preview=True)
    p_undo.add_argument('canvas', type=Path)
    p_undo.add_argument('steps', type=int, nargs='?', default=1)
    p_undo.add_argument('--expected-rev', dest='expected_rev', type=int, default=None,
                        help='Reject the undo if the canvas is no longer at this revision')

    # branch
    p_br = add_common(subparsers.add_parser('branch', help='Create an independent clean copy'), preview=True)
    p_br.add_argument('canvas', type=Path)
    p_br.add_argument('destination', type=Path)
    p_br.add_argument('--lock-shape', action='store_true', default=None)
    p_br.add_argument('--unlock-shape', dest='lock_shape', action='store_false')
    p_br.add_argument('--stage', choices=core.VALID_STAGES)
    p_br.add_argument('--export', dest='do_export', action='store_true', help='Also export formal PNGs')
    p_br.add_argument('--scale', type=int, default=None)
    p_br.add_argument('--bg')

    # export
    p_exp = add_common(subparsers.add_parser('export', help='Write formal deliverable PNGs beside the canvas'))
    p_exp.add_argument('canvas', type=Path)
    p_exp.add_argument('--scale', type=int, default=None)
    p_exp.add_argument('--bg')
    p_exp.add_argument('--checker', action='store_true', help='Also export pure transparent-checkerboard preview')
    p_exp.add_argument('--numbered', action='store_true', help='Also export numbered preview')
    p_exp.add_argument('--full', action='store_true', help='Allow full numbered export on >32x32 canvases')

    # board
    p_brd = add_common(subparsers.add_parser('board', help='Build a modular human-review stage sheet'))
    p_brd.add_argument('output', type=Path)
    p_brd.add_argument('canvases', type=Path, nargs='+')
    p_brd.add_argument('--labels', help='Comma-separated stage labels')
    p_brd.add_argument('--title', default='PixelPad Review Board')
    p_brd.add_argument('--recommend', type=int, default=None)
    p_brd.add_argument('--ref', type=Path, default=None)
    p_brd.add_argument('--scale', type=int, default=None)
    p_brd.add_argument('--bg')

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, 'as_json', False))

    if args.command == 'create':
        doc = core.create_canvas(args.size, args.palette, goal=args.goal, stage=args.stage, layered=args.layers)
        core.save_canvas(args.canvas, doc, create=True)
        previews = render.refresh_work_previews(args.canvas, doc, enabled=_auto_preview_enabled(args))
        payload = {
            'canvas': str(args.canvas),
            'width': doc['width'],
            'height': doc['height'],
            'rev': doc['state']['rev'],
            'stage': doc['design']['stage'],
            'format': doc['format'],
            'layers': core.layer_summaries(doc),
            'previews': previews['files'],
            'preview_error': previews['error'],
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"Created {args.canvas} ({doc['width']}x{doc['height']}, r0, stage={doc['design']['stage']})")
            if previews['files']:
                print('Previews: ' + ' | '.join(f'{k}={v}' for k, v in previews['files'].items()))
            elif previews['error']:
                print(f"[warning] Auto-preview failed: {previews['error']}")
        return

    if args.command == 'paint':
        stroke_lines: list[list[str]] = []
        if args.stroke_file:
            raw = sys.stdin.read() if args.stroke_file == '-' else Path(args.stroke_file).read_text(encoding='utf-8-sig')
            stroke_lines.extend(core.parse_stroke_line(line) for line in raw.lstrip('\ufeff').splitlines())
        if args.inline:
            stroke_lines.extend(core.parse_stroke_line(item) for item in args.inline)
        core.check(any(stroke_lines), 'Provide strokes via --do, --file, or --file - (stdin)')

        res, before, after = core.commit_strokes(
            args.canvas,
            stroke_lines,
            default_obj=args.default_obj,
            dry_run=args.dry_run,
            expected_rev=args.expected_rev,
            default_layer=args.default_layer,
        )
        previews = {'files': {}, 'error': None}
        if res['committed']:
            previews = render.refresh_work_previews(
                args.canvas,
                after,
                previous_doc=before,
                diff=res,
                enabled=_auto_preview_enabled(args),
            )
        _emit_mutation(res, previews, as_json)
        return

    if args.command == 'obj':
        act = args.obj_action
        if act == 'list':
            doc = core.load_canvas(args.canvas)
            stats = core.derive_object_stats(doc)
            if as_json:
                print(json.dumps({'canvas': str(args.canvas), 'objects': stats}, ensure_ascii=False))
            else:
                if not stats:
                    print('(no semantic objects)')
                else:
                    for oid in sorted(stats.keys()):
                        o = stats[oid]
                        bbox = o['tree_bbox'] or o['bbox']
                        btxt = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'empty'
                        print(f"{oid} ({o['name']}, {o['kind']}): px={o['pixel_count']}/{o['tree_pixel_count']} bbox={btxt} locked={o['locked']}")
            return
        if act == 'info':
            doc = core.load_canvas(args.canvas)
            stats = core.derive_object_stats(doc)
            core.check(args.obj_id in stats, f'Unknown object {args.obj_id!r}')
            info = stats[args.obj_id]
            if as_json:
                print(json.dumps(info, ensure_ascii=False))
            else:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            return

        def _mut(doc: dict[str, Any]) -> None:
            if act == 'set':
                core.upsert_object(
                    doc, args.obj_id,
                    name=args.name, parent=args.parent, kind=args.kind,
                    role=args.role, z=args.z, notes=args.notes,
                )
            elif act == 'rename':
                core.rename_object(doc, args.old_id, args.new_id)
            elif act == 'delete':
                core.delete_object(doc, args.obj_id, erase_pixels=args.erase)
            elif act in ('lock', 'unlock'):
                core.check(args.obj_id in doc['objects'], f'Unknown object {args.obj_id!r}')
                doc['objects'][args.obj_id]['locked'] = (act == 'lock')
            elif act == 'move':
                core.move_object(doc, args.obj_id, args.dx, args.dy, include_children=args.tree)

        res, before, after = core.commit_mutation(args.canvas, _mut, summary=f'obj {act}')
        previews = {'files': {}, 'error': None}
        if res['committed']:
            previews = render.refresh_work_previews(
                args.canvas, after, previous_doc=before, diff=res, enabled=_auto_preview_enabled(args)
            )
        _emit_mutation(res, previews, as_json)
        return

    if args.command == 'design':
        has_updates = any(x is not None for x in (
            args.goal, args.stage, args.composition, args.must_keep,
            args.features, args.relations, args.todo, args.lock_shape,
        ))
        if not has_updates:
            doc = core.load_canvas(args.canvas)
            payload = {'design': doc['design'], 'state': doc['state']}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        def _mut_design(doc: dict[str, Any]) -> None:
            d = doc['design']
            if args.goal is not None:
                d['goal'] = args.goal
            if args.stage is not None:
                d['stage'] = args.stage
            if args.composition is not None:
                d['composition'] = args.composition
            if args.must_keep is not None:
                d['must_keep'] = list(args.must_keep)
            if args.features is not None:
                d['features'] = list(args.features)
            if args.relations is not None:
                d['relations'] = list(args.relations)
            if args.todo is not None:
                d['todo'] = list(args.todo)
            if args.lock_shape is not None:
                doc['state']['locked'] = bool(args.lock_shape)

        res, before, after = core.commit_mutation(args.canvas, _mut_design, summary='design update')
        previews = {'files': {}, 'error': None}
        if res['committed']:
            previews = render.refresh_work_previews(
                args.canvas, after, previous_doc=before, diff=res, enabled=_auto_preview_enabled(args)
            )
        _emit_mutation(res, previews, as_json)
        return

    if args.command == 'inspect':
        doc = core.load_canvas(args.canvas)
        if args.ids:
            rows = core.query_cells(doc, args.ids)
            if as_json:
                print(json.dumps({'canvas': str(args.canvas), 'cells': rows}, ensure_ascii=False))
            else:
                for r in rows:
                    otxt = f" obj={r['obj']}" if r['obj'] else ''
                    ltxt = f" layer={r['layer']}" if r.get('layer') else ''
                    print(f"{r['id']}: x={r['x']} y={r['y']} index={r['index']} {r['color']}{otxt}{ltxt}")
            return
        if args.obj:
            stats = core.derive_object_stats(doc)
            core.check(args.obj in stats, f'Unknown object {args.obj!r}')
            print(json.dumps(stats[args.obj], ensure_ascii=False, indent=None if as_json else 2))
            return
        if args.history:
            hist = core.load_history(args.canvas, doc['state']['rev'])
            entries = [
                {'steps_back': i, 'prev_rev': e['rev'], 'summary': e.get('summary', 'edit')}
                for i, e in enumerate(reversed(hist), 1)
            ]
            if as_json:
                print(json.dumps({'canvas': str(args.canvas), 'rev': doc['state']['rev'], 'history': entries}, ensure_ascii=False))
            else:
                print(f"{args.canvas} | rev=r{doc['state']['rev']} | undo_depth={len(entries)}")
                for e in entries:
                    print(f"  -{e['steps_back']}: prev_rev=r{e['prev_rev']} | {e['summary']}")
            return
        if args.diff:
            other = core.load_canvas(args.diff)
            diff = core.compute_diff(other, doc)
            if as_json:
                print(json.dumps(diff, ensure_ascii=False))
            else:
                bbox = diff['bbox']
                btxt = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
                print(
                    f"Diff {args.diff.name} -> {args.canvas.name}: visual={diff['visual_changed']} | "
                    f"index={diff['index_changed']} | shape={diff['shape_changed']} | "
                    f"owner={diff['owner_changed']} | layers={diff.get('layers_changed', False)} | "
                    f"palette={diff['palette_changed']} | area={btxt}"
                )
            return

        hist = core.load_history(args.canvas, doc['state']['rev'])
        st = core.canvas_status(doc, undo_depth=len(hist))
        if as_json:
            print(json.dumps(st, ensure_ascii=False))
        else:
            print(_format_status(st))
        return

    if args.command == 'view':
        doc = core.load_canvas(args.canvas)
        if args.mode == 'compare':
            if args.against:
                prev_doc = core.load_canvas(args.against)
                labels = (args.against.stem, args.canvas.stem)
            else:
                prev_doc = core.previous_snapshot_doc(args.canvas, doc)
                labels = (f"Prev (r{prev_doc['state']['rev']})", f"Current (r{doc['state']['rev']})")
            img = render.render_compare_image(
                prev_doc, doc, scale=args.scale, background=args.bg, include_diff=args.diff, labels=labels
            )
        else:
            region = tuple(args.region) if args.region else None
            if args.obj:
                core.check(region is None, 'Pass either --obj or --region, not both')
                region = core.object_focus_region(doc, args.obj, padding=args.pad)
            img = render.render_image(
                doc,
                mode=args.mode,
                background=args.bg,
                scale=args.scale,
                region=region,
                tile_seam=args.tile_seam,
                allow_large_numbered=args.full,
            )
        w, h = render.save_png_atomic(img, args.output)
        if as_json:
            print(json.dumps({'output': str(args.output), 'width': w, 'height': h, 'mode': args.mode}, ensure_ascii=False))
        else:
            print(f'{args.output} ({w}x{h})')
        return

    if args.command == 'undo':
        res, before, after = core.undo_canvas(args.canvas, steps=args.steps, expected_rev=args.expected_rev)
        previews = render.refresh_work_previews(
            args.canvas, after, previous_doc=before, diff=res, enabled=_auto_preview_enabled(args)
        )
        _emit_mutation(res, previews, as_json)
        return

    if args.command == 'branch':
        src = core.load_canvas(args.canvas)
        copy_doc = core.clone_canvas(src, lock_shape=args.lock_shape, stage=args.stage)
        core.save_canvas(args.destination, copy_doc, create=True)
        previews = render.refresh_work_previews(args.destination, copy_doc, enabled=_auto_preview_enabled(args))
        exported: list[str] = []
        if args.do_export:
            eff_scale = args.scale or render.smart_export_scale(copy_doc['width'], copy_doc['height'])
            core.check(eff_scale > 1, 'Export scale must be > 1')
            p_scaled = args.destination.with_name(f'{args.destination.stem}-{eff_scale}x.png')
            p_native = args.destination.with_suffix('.png')
            render.save_png_atomic(render.render_image(copy_doc, mode='clean', background=args.bg, scale=eff_scale), p_scaled)
            render.save_png_atomic(render.render_image(copy_doc, mode='native', background=args.bg), p_native)
            exported.extend([str(p_native), str(p_scaled)])
        payload = {
            'source': str(args.canvas),
            'destination': str(args.destination),
            'locked': copy_doc['state']['locked'],
            'stage': copy_doc['design']['stage'],
            'previews': previews['files'],
            'exported': exported,
            'preview_error': previews['error'],
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(
                f"Branched {args.canvas} -> {args.destination} "
                f"({copy_doc['width']}x{copy_doc['height']}, locked={copy_doc['state']['locked']}, stage={copy_doc['design']['stage']})"
            )
            if previews['files']:
                print('Previews: ' + ' | '.join(f'{k}={v}' for k, v in previews['files'].items()))
            if exported:
                print('Exported: ' + ' | '.join(exported))
        return

    if args.command == 'export':
        doc = core.load_canvas(args.canvas)
        eff_scale = args.scale if args.scale is not None else render.smart_export_scale(doc['width'], doc['height'])
        core.check(eff_scale > 1, 'Export scale must be > 1')
        outputs: list[dict[str, Any]] = []

        p_scaled = args.canvas.with_name(f'{args.canvas.stem}-{eff_scale}x.png')
        w, h = render.save_png_atomic(render.render_image(doc, mode='clean', background=args.bg, scale=eff_scale), p_scaled)
        outputs.append({'kind': 'scaled', 'path': str(p_scaled), 'width': w, 'height': h})

        p_native = args.canvas.with_suffix('.png')
        w, h = render.save_png_atomic(render.render_image(doc, mode='native', background=args.bg), p_native)
        outputs.append({'kind': 'native', 'path': str(p_native), 'width': w, 'height': h})

        if args.checker:
            p_chk = args.canvas.with_name(f'{args.canvas.stem}-checker.png')
            w, h = render.save_png_atomic(render.render_image(doc, mode='checker', scale=eff_scale), p_chk)
            outputs.append({'kind': 'checker', 'path': str(p_chk), 'width': w, 'height': h})

        if args.numbered:
            p_num = args.canvas.with_name(f'{args.canvas.stem}-numbered.png')
            w, h = render.save_png_atomic(
                render.render_image(doc, mode='numbered', background=args.bg, scale=1, allow_large_numbered=args.full),
                p_num,
            )
            outputs.append({'kind': 'numbered', 'path': str(p_num), 'width': w, 'height': h})

        if as_json:
            print(json.dumps({'canvas': str(args.canvas), 'rev': doc['state']['rev'], 'outputs': outputs}, ensure_ascii=False))
        else:
            for item in outputs:
                print(f"{item['path']} ({item['width']}x{item['height']})")
        return

    if args.command == 'board':
        raw_labels = [s.strip() for s in args.labels.split(',')] if args.labels else []
        stages = []
        for idx, path in enumerate(args.canvases):
            label = raw_labels[idx] if idx < len(raw_labels) and raw_labels[idx] else path.stem
            stages.append((label, core.load_canvas(path)))
        img = render.render_board_image(
            stages,
            title=args.title,
            recommend_index=args.recommend,
            ref_image_path=args.ref,
            scale=args.scale,
            background=args.bg,
        )
        w, h = render.save_png_atomic(img, args.output)
        if as_json:
            print(json.dumps({'output': str(args.output), 'width': w, 'height': h, 'stages': len(stages)}, ensure_ascii=False))
        else:
            print(f'{args.output} ({w}x{h})')
        return


if __name__ == '__main__':
    try:
        main()
    except ImportError as error:
        sys.exit(f'PNG rendering requires Pillow >= 10.1: {error}')
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f'pixelpad: {error}')
