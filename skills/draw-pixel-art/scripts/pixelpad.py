"""PixelPad CLI: indexed pixel canvas with automatic visual feedback previews.

Coordinates and cell IDs start at 1 (top-left, row-major). Colour 0 erases.
Requires Python 3.10+. PNG rendering requires Pillow 10.1+; pass --no-preview
(or set PIXELPAD_NO_PREVIEW=1) for pure-JSON workflows without Pillow.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Ensure sibling pixelpad_core.py can be imported from any working directory or path.
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pixelpad_core as core


def _auto_preview_enabled(args: argparse.Namespace) -> bool:
    if getattr(args, 'no_preview', False):
        return False
    env = os.environ.get('PIXELPAD_NO_PREVIEW', '').strip().lower()
    return env not in ('1', 'true', 'yes', 'on')


def _print_result(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
        return

    rev = payload.get('rev', 0)
    if payload.get('dry_run'):
        print(
            f"Dry run only (rev r{rev}). "
            f"Would change: {payload['index_changed']} index cells, "
            f"{payload['visual_changed']} visual cells; "
            f"palette changed: {payload['palette_changed']}."
        )
        return

    if 'steps_undone' in payload:
        print(
            f"Undone: {payload['steps_undone']} | rev=r{rev} | "
            f"visual_changed={payload['visual_changed']} | undo_left={payload['undo_depth']}"
        )
    elif 'committed' in payload:
        if not payload['committed']:
            print(f"No changes; revision unchanged (r{rev}).")
            return
        bbox = payload.get('bbox')
        bbox_text = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
        print(
            f"Committed r{rev} | changed_indices={payload['index_changed']} | "
            f"visual_changed={payload['visual_changed']} | shape_changed={payload['shape_changed']} | "
            f"palette_changed={payload['palette_changed']} | area={bbox_text} | undo={payload['undo_depth']}"
        )

    previews = payload.get('previews') or {}
    if previews:
        parts = [f"{k}={v}" for k, v in previews.items()]
        print('Previews: ' + ' | '.join(parts))
        primary = previews.get('clean') or previews.get('checker') or previews.get('native')
        if primary:
            print(f'[visual] Inspect updated preview image with your image viewer: {primary}')
    elif payload.get('preview_error'):
        print(f"[warning] Auto-preview failed (stale previews cleared): {payload['preview_error']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', dest='as_json', action='store_true', help='Emit machine-readable JSON output')
    commands = parser.add_subparsers(dest='command', required=True)

    def add_canvas_cmd(name: str, summary: str, *, preview_flag: bool = False) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=summary, description=summary)
        sub.add_argument('canvas', type=Path, help='Path to a .json canvas')
        sub.add_argument('--json', dest='as_json', action='store_true', help='Emit JSON summary')
        if preview_flag:
            sub.add_argument('--no-preview', action='store_true', help='Skip auto-preview PNG generation')
        return sub

    create = add_canvas_cmd('new', 'New transparent canvas. Index 0 is reserved.', preview_flag=True)
    create.add_argument('--size', default='16x16', help='WIDTHxHEIGHT (each 1..128, e.g. 16x16, 32x24)')
    create.add_argument('--palette', help='"1=#C13436;2=#FBB244"')

    branch = add_canvas_cmd('fork', 'Independent copy, optionally preserving the opaque mask', preview_flag=True)
    branch.add_argument('destination', type=Path)
    branch.add_argument('--lock-shape', action='store_true')

    ckpt = add_canvas_cmd(
        'checkpoint',
        'Save a frozen stage copy without clearing working undo history',
        preview_flag=True,
    )
    ckpt.add_argument('destination', type=Path)
    ckpt.add_argument('--lock-shape', action='store_true')
    ckpt.add_argument('--export', dest='do_export', action='store_true', help='Also export formal PNGs for the checkpoint')
    ckpt.add_argument('--scale', type=int, default=None, help='Export scale when --export is set')
    ckpt.add_argument('--bg', help='"#RRGGBB" background when --export is set')

    for name, summary in core.STROKES.items():
        sub = add_canvas_cmd(name, summary, preview_flag=True)
        sub.add_argument('words', nargs='+', metavar='VALUE')
        sub.add_argument('--dry-run', action='store_true')

    batch = add_canvas_cmd('batch', 'Apply one stroke per line as a single undoable edit', preview_flag=True)
    batch.add_argument('file', help='UTF-8 text file, or - for stdin')
    batch.add_argument('--dry-run', action='store_true')

    undo_cmd = add_canvas_cmd('undo', 'Undo one or more edits', preview_flag=True)
    undo_cmd.add_argument('steps', type=int, nargs='?', default=1)

    get_cmd = add_canvas_cmd('get', 'Read IDs, coordinates and colours')
    get_cmd.add_argument('ids')

    add_canvas_cmd('info', 'Inspect palette, counts, revision, lock and undo depth')
    add_canvas_cmd('history', 'List available undo snapshots on this canvas')

    view = add_canvas_cmd('view', 'Render an on-demand inspection view without changing the canvas')
    view.add_argument('output', type=Path)
    view.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'))
    view.add_argument('--scale', type=int, default=1)
    view.add_argument('--bg', help='"#RRGGBB"; default: transparent (or checker for numbered/checker modes)')
    view.add_argument('--tile', type=int, default=1, help='Repeat canvas NxN (e.g. 3 for 3x3 seamless tile check)')
    view.add_argument('--tile-seam', action='store_true', help='Draw subtle tile boundary guides when --tile > 1')
    view.add_argument('--full', action='store_true', help='Allow full-canvas numbered view on large canvases (>32x32)')
    modes = view.add_mutually_exclusive_group()
    for mode in ('numbered', 'gray', 'silhouette', 'checker', 'grid', 'bg-pair'):
        modes.add_argument('--' + mode, dest='mode', action='store_const', const=mode)

    compare = add_canvas_cmd('compare', 'Render a before/after visual comparison (vs previous undo or another JSON)')
    compare.add_argument('output', type=Path)
    compare.add_argument('--against', type=Path, help='Earlier/other JSON canvas to compare against (default: previous undo)')
    compare.add_argument('--diff', action='store_true', help='Include a third diff highlight panel')
    compare.add_argument('--scale', type=int, default=None)
    compare.add_argument('--bg', help='"#RRGGBB"; default: transparent checkerboard')

    diff_cmd = commands.add_parser('diff', help='Compare two JSON canvases and report exact cell/palette differences')
    diff_cmd.add_argument('before', type=Path)
    diff_cmd.add_argument('after', type=Path)
    diff_cmd.add_argument('--output', type=Path, help='Optional PNG path for visual before/after/diff comparison')
    diff_cmd.add_argument('--scale', type=int, default=None)
    diff_cmd.add_argument('--bg', help='"#RRGGBB"; default: transparent checkerboard')
    diff_cmd.add_argument('--json', dest='as_json', action='store_true')

    export = add_canvas_cmd('export', 'Write formal deliverable PNGs beside the canvas')
    export.add_argument('--scale', type=int, default=None, help='Integer preview scale (default: 16 for <=32, 8 for <=64, 4 for <=128)')
    export.add_argument('--bg', help='"#RRGGBB"; default: transparent')
    export.add_argument('--checker', action='store_true', help='Also export a pure transparent-checkerboard preview')
    export.add_argument('--numbered', action='store_true', help='Also export a numbered preview')
    export.add_argument('--full', action='store_true', help='Allow full numbered export on large canvases (>32x32)')

    board_cmd = commands.add_parser('board', help='Build a modular human-review board from real existing stage canvases')
    board_cmd.add_argument('output', type=Path, help='Output .png path')
    board_cmd.add_argument('canvases', type=Path, nargs='+', help='1..8 stage .json files')
    board_cmd.add_argument('--labels', help='Comma-separated stage titles (defaults to file stems)')
    board_cmd.add_argument('--title', default='PixelPad Review Board', help='Header title')
    board_cmd.add_argument('--recommend', type=int, default=None, help='1-based index of recommended stage')
    board_cmd.add_argument('--ref', type=Path, default=None, help='Optional reference image pasted unmodified for human review only')
    board_cmd.add_argument('--scale', type=int, default=None)
    board_cmd.add_argument('--bg', help='"#RRGGBB"; default: transparent checkerboard')
    board_cmd.add_argument('--json', dest='as_json', action='store_true')

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, 'as_json', False))

    if args.command == 'new':
        board = core.new_canvas(args.size, args.palette)
        core.save_canvas(args.canvas, board, create=True)
        preview = core.refresh_work_previews(args.canvas, board, enabled=_auto_preview_enabled(args))
        payload = {
            'canvas': str(args.canvas),
            'w': board['w'],
            'h': board['h'],
            'rev': board['rev'],
            'previews': preview['files'],
            'preview_error': preview['error'],
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"Created {args.canvas} ({board['w']}x{board['h']}, r0)")
            if preview['files']:
                print('Previews: ' + ' | '.join(f'{k}={v}' for k, v in preview['files'].items()))
            elif preview['error']:
                print(f"[warning] Auto-preview failed: {preview['error']}")
        return

    if args.command == 'diff':
        before = core.load_canvas(args.before)
        after = core.load_canvas(args.after)
        diff = core.compute_diff(before, after)
        out_info = None
        if args.output:
            img = core.render_compare_image(
                before,
                after,
                scale=args.scale,
                background=args.bg,
                include_diff=True,
                labels=(args.before.stem, args.after.stem),
            )
            w, h = core.save_png_atomic(img, args.output)
            out_info = f'{args.output} ({w}x{h})'
        payload = {
            'before': str(args.before),
            'after': str(args.after),
            'index_changed': diff['index_changed'],
            'visual_changed': diff['visual_changed'],
            'shape_changed': diff['shape_changed'],
            'palette_changed': diff['palette_changed'],
            'bbox': diff['bbox'],
            'sample_ids': diff['changed_ids'][:64],
            'output': str(args.output) if args.output else None,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            bbox = diff['bbox']
            bbox_text = f"({bbox[0]},{bbox[1]}) {bbox[2]}x{bbox[3]}" if bbox else 'none'
            print(
                f"Diff {args.before.name} -> {args.after.name}: "
                f"visual_changed={diff['visual_changed']} | index_changed={diff['index_changed']} | "
                f"shape_changed={diff['shape_changed']} | palette_changed={diff['palette_changed']} | area={bbox_text}"
            )
            if diff['changed_ids']:
                shown = ','.join(str(i) for i in diff['changed_ids'][:32])
                extra = f" ... (+{len(diff['changed_ids']) - 32} more)" if len(diff['changed_ids']) > 32 else ''
                print(f'Changed IDs: {shown}{extra}')
            if out_info:
                print(out_info)
        return

    if args.command == 'board':
        raw_labels = [s.strip() for s in args.labels.split(',')] if args.labels else []
        stages = []
        for idx, path in enumerate(args.canvases):
            label = raw_labels[idx] if idx < len(raw_labels) and raw_labels[idx] else path.stem
            stages.append((label, core.load_canvas(path)))
        img = core.render_board_image(
            stages,
            title=args.title,
            recommend_index=args.recommend,
            ref_image_path=args.ref,
            scale=args.scale,
            background=args.bg,
        )
        w, h = core.save_png_atomic(img, args.output)
        if as_json:
            print(json.dumps({'output': str(args.output), 'width': w, 'height': h, 'stages': len(stages)}, ensure_ascii=False))
        else:
            print(f'{args.output} ({w}x{h})')
        return

    path = args.canvas
    if args.command in ('fork', 'checkpoint'):
        board = core.load_canvas(path)
        copy = core.clone_board(board, lock_shape=args.lock_shape)
        core.save_canvas(args.destination, copy, create=True)
        preview = core.refresh_work_previews(args.destination, copy, enabled=_auto_preview_enabled(args))
        exported: list[str] = []
        if args.command == 'checkpoint' and args.do_export:
            eff_scale = args.scale or core.smart_export_scale(copy['w'], copy['h'])
            core.check(eff_scale > 1, 'Preview scale must be greater than 1')
            p_scaled = args.destination.with_name(f'{args.destination.stem}-{eff_scale}x.png')
            p_native = args.destination.with_suffix('.png')
            core.save_png_atomic(core.render_image(copy, background=args.bg, scale=eff_scale), p_scaled)
            core.save_png_atomic(core.render_image(copy, background=args.bg, scale=1), p_native)
            exported.extend([str(p_native), str(p_scaled)])
        payload = {
            'source': str(path),
            'destination': str(args.destination),
            'locked': copy['locked'],
            'w': copy['w'],
            'h': copy['h'],
            'previews': preview['files'],
            'exported': exported,
            'preview_error': preview['error'],
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            verb = 'Checkpointed' if args.command == 'checkpoint' else 'Forked'
            print(f"{verb} {path} -> {args.destination} ({copy['w']}x{copy['h']}, locked={copy['locked']})")
            if preview['files']:
                print('Previews: ' + ' | '.join(f'{k}={v}' for k, v in preview['files'].items()))
            if exported:
                print('Exported: ' + ' | '.join(exported))
        return

    if args.command == 'info':
        board = core.load_canvas(path)
        info = core.canvas_info(board)
        if as_json:
            print(json.dumps(info, ensure_ascii=False))
        else:
            print(
                f"{info['w']}x{info['h']} | rev=r{info['rev']} | locked={info['locked']} | "
                f"undo={info['undo_depth']} | opaque={info['opaque_cells']}/{info['total_cells']} | "
                f"used_colors={info['used_colors']}"
            )
            for entry in info['palette']:
                print(f"{entry['i']:3} {entry['v']:<11} {entry['count']:5} px")
        return

    if args.command == 'history':
        board = core.load_canvas(path)
        entries = core.history_entries(board)
        if as_json:
            print(json.dumps({'canvas': str(path), 'rev': board.get('rev', 0), 'history': entries}, ensure_ascii=False))
        else:
            print(f"{path} | rev=r{board.get('rev', 0)} | undo_depth={len(entries)}")
            for item in entries:
                print(
                    f"  -{item['steps_back']}: prev_rev=r{item['prev_rev']} | "
                    f"visual_changed={item['visual_changed']} | rows={item['rows_saved']} | {item['summary']}"
                )
        return

    if args.command == 'get':
        board = core.load_canvas(path)
        rows = core.query_cells(board, args.ids)
        if as_json:
            print(json.dumps({'canvas': str(path), 'cells': rows}, ensure_ascii=False))
        else:
            for item in rows:
                print(f"{item['id']}: x={item['x']} y={item['y']} index={item['index']} {item['color']}")
        return

    if args.command == 'view':
        board = core.load_canvas(path)
        mode = args.mode or 'plain'
        region = tuple(args.region) if args.region else None
        img = core.render_image(
            board,
            background=args.bg,
            scale=args.scale,
            mode=mode,
            region=region,
            tile=args.tile,
            tile_seam=args.tile_seam,
            allow_large_numbered=args.full,
        )
        w, h = core.save_png_atomic(img, args.output)
        if as_json:
            print(json.dumps({'output': str(args.output), 'width': w, 'height': h, 'mode': mode}, ensure_ascii=False))
        else:
            print(f'{args.output} ({w}x{h})')
        return

    if args.command == 'compare':
        current = core.load_canvas(path)
        if args.against:
            previous = core.load_canvas(args.against)
            labels = (args.against.stem, path.stem)
        else:
            previous = core.reconstruct_previous_board(current, steps=1)
            labels = ('Previous', f"Current (r{current.get('rev', 0)})")
        img = core.render_compare_image(
            previous,
            current,
            scale=args.scale,
            background=args.bg,
            include_diff=args.diff,
            labels=labels,
        )
        w, h = core.save_png_atomic(img, args.output)
        diff = core.compute_diff(previous, current)
        if as_json:
            print(json.dumps({
                'output': str(args.output),
                'width': w,
                'height': h,
                'visual_changed': diff['visual_changed'],
                'shape_changed': diff['shape_changed'],
                'bbox': diff['bbox'],
            }, ensure_ascii=False))
        else:
            print(f"{args.output} ({w}x{h}) | visual_changed={diff['visual_changed']} | shape_changed={diff['shape_changed']}")
        return

    if args.command == 'export':
        board = core.load_canvas(path)
        eff_scale = args.scale if args.scale is not None else core.smart_export_scale(board['w'], board['h'])
        core.check(eff_scale > 1, 'Preview scale must be greater than 1')
        outputs: list[dict] = []

        p_scaled = path.with_name(f'{path.stem}-{eff_scale}x.png')
        w, h = core.save_png_atomic(core.render_image(board, background=args.bg, scale=eff_scale, mode='plain'), p_scaled)
        outputs.append({'kind': 'scaled', 'path': str(p_scaled), 'width': w, 'height': h})

        p_native = path.with_suffix('.png')
        w, h = core.save_png_atomic(core.render_image(board, background=args.bg, scale=1, mode='plain'), p_native)
        outputs.append({'kind': 'native', 'path': str(p_native), 'width': w, 'height': h})

        if args.checker:
            p_checker = path.with_name(f'{path.stem}-checker.png')
            w, h = core.save_png_atomic(core.render_image(board, scale=eff_scale, mode='checker'), p_checker)
            outputs.append({'kind': 'checker', 'path': str(p_checker), 'width': w, 'height': h})

        if args.numbered:
            p_num = path.with_name(f'{path.stem}-numbered.png')
            w, h = core.save_png_atomic(
                core.render_image(board, background=args.bg, scale=1, mode='numbered', allow_large_numbered=args.full),
                p_num,
            )
            outputs.append({'kind': 'numbered', 'path': str(p_num), 'width': w, 'height': h})

        if as_json:
            print(json.dumps({'canvas': str(path), 'rev': board.get('rev', 0), 'outputs': outputs}, ensure_ascii=False))
        else:
            for item in outputs:
                print(f"{item['path']} ({item['width']}x{item['height']})")
        return

    if args.command == 'undo':
        payload = core.undo_canvas(path, args.steps, auto_preview=_auto_preview_enabled(args))
        _print_result(payload, as_json)
        return

    if args.command == 'batch':
        raw = sys.stdin.read() if args.file == '-' else Path(args.file).read_text(encoding='utf-8-sig')
        stroke_lines = [core.parse_stroke_line(line) for line in raw.lstrip('\ufeff').splitlines()]
        payload = core.commit_strokes(
            path,
            stroke_lines,
            dry_run=args.dry_run,
            auto_preview=_auto_preview_enabled(args),
            summary=f"batch({sum(1 for s in stroke_lines if s)} ops)",
        )
        _print_result(payload, as_json)
        return

    # Single stroke command: fill, px, row, col, rect, colors
    payload = core.commit_strokes(
        path,
        [[args.command, *args.words]],
        dry_run=args.dry_run,
        auto_preview=_auto_preview_enabled(args),
        summary=args.command,
    )
    _print_result(payload, as_json)


if __name__ == '__main__':
    try:
        main()
    except ImportError as error:
        sys.exit(f'PNG export requires Pillow >= 10.1: {error}')
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f'pixelpad: {error}')
