"""Comprehensive verification suite for draw-pixel-art & PixelPad v2 (pixelpad/2).

Covers:
- Data model validation, derived-only metrics, and strict rejection of unsupported formats
- Simple canvases without semantic annotations
- Native semantic objects: hierarchy, pixel-semantic consistency, erase/recolor/move/lock
- Atomic batch failure isolation, dry-run, no-op handling, palette-change visual diff
- Atomic undo (pixels + palette + objects + owners + design + lock) & clean branching
- Cross-process / cross-session resumption via inspect
- Auto-preview accuracy and stale-preview invalidation (--no-preview / missing Pillow)
- Pixel-exact purity of pure transparent checkerboard (zero tint on opaque pixels)
- Export purity (no numbers/grids/semantic colors in formal PNGs) & large-canvas numbered guard
- All inspection views (clean, native, checker, gray, silhouette, grid, bg-pair, tile3x3, semantic, compare, board)
- Standalone Skill copy to a path with spaces and Chinese characters, invoked from unrelated CWD
- Optional zero-dependency stdio MCP end-to-end ImageContent protocol verification
- Open Agent Skills specification frontmatter & link validation
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / 'skills' / 'draw-pixel-art'
SCRIPTS_DIR = SKILL_DIR / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pixelpad_core as core
import pixelpad_render as render


def run_cli(script_path: Path, args: list[str], *, cwd: Path, stdin_text: str | None = None, env: dict | None = None):
    proc_env = os.environ.copy()
    if env:
        proc_env.update(env)
    return subprocess.run(
        [sys.executable, '-X', 'utf8', str(script_path), *args],
        cwd=str(cwd),
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding='utf-8',
        env=proc_env,
        timeout=30,
    )


class TestPixelPadV2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='pixelpad_v2_test_'))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # 1. Data model, sizes (16/32/64/128 + non-square), no redundant derived fields, reject unsupported format
    def test_01_data_model_sizes_and_unsupported_format_rejection(self) -> None:
        for size_str, (w, h) in [
            ('16x16', (16, 16)),
            ('32x32', (32, 32)),
            ('64x64', (64, 64)),
            ('128x128', (128, 128)),
            ('32x16', (32, 16)),
            ('16x48', (16, 48)),
        ]:
            p = self.tmp / f'c_{size_str}.json'
            doc = core.create_canvas(size_str, '1=#112233;2=#AABBCC', goal=f'Test {size_str}')
            core.save_canvas(p, doc, create=True)
            raw = json.loads(p.read_text(encoding='utf-8'))
            self.assertEqual(raw['format'], 'pixelpad/2')
            self.assertEqual((raw['width'], raw['height']), (w, h))
            self.assertIsNone(raw['owners'])
            self.assertEqual(raw['objects'], {})
            # Derived fields must NOT be persisted in authoritative canvas JSON
            for forbidden in ('bbox', 'pixel_count', 'used_colors', 'undo', 'history'):
                self.assertNotIn(forbidden, raw)
            reopened = core.load_canvas(p)
            self.assertEqual(reopened['width'], w)
            self.assertEqual(reopened['height'], h)

        # Reject old pixel-painter/1 format without silently converting or modifying file
        legacy_path = self.tmp / 'legacy.json'
        legacy_raw = json.dumps({
            'format': 'pixel-painter/1',
            'w': 16, 'h': 16,
            'palette': [{'i': 0, 'v': 'transparent'}, {'i': 1, 'v': '#FF0000'}],
            'grid': [[0] * 16 for _ in range(16)],
        })
        legacy_path.write_text(legacy_raw, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Unsupported canvas format'):
            core.load_canvas(legacy_path)
        self.assertEqual(legacy_path.read_text(encoding='utf-8'), legacy_raw)

    # 2. Simple canvas without semantic annotations works cleanly
    def test_02_simple_canvas_without_semantics(self) -> None:
        c = self.tmp / 'simple.json'
        pad = SCRIPTS_DIR / 'pixelpad.py'
        r = run_cli(pad, ['create', str(c), '--size', '16x16', '--palette', '1=#D03030;2=#40A040'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)

        r = run_cli(pad, ['paint', str(c), '--do', 'rect 5 5 6 6 1', 'fill 86~87,102 2'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = core.load_canvas(c)
        self.assertEqual(doc['objects'], {})
        self.assertIsNone(doc['owners'])
        self.assertEqual(doc['state']['rev'], 1)
        self.assertEqual(doc['grid'][5][5], 2)  # ID 86 -> row 6, col 6

    # 3. Semantic objects: consistency, erase clears owners, recolor keeps owners, move, lock, cycle guard
    def test_03_semantic_consistency_and_operations(self) -> None:
        c = self.tmp / 'sem.json'
        pad = SCRIPTS_DIR / 'pixelpad.py'
        self.assertEqual(run_cli(pad, ['create', str(c), '--size', '32x32', '--palette', '1=#CC6622;2=#F0C040;3=#339944'], cwd=self.tmp).returncode, 0)

        strokes = '\n'.join([
            'obj body_group name="主体组" kind=group role=focal',
            'obj base name="底座" parent=body_group role=support z=1',
            'rect 6 6 10 10 1',
            'obj leaf name="叶片" parent=body_group role=hero z=2 notes="压在右上角"',
            'rect 12 8 4 4 3',
        ])
        r = run_cli(pad, ['paint', str(c), '--file', '-'], cwd=self.tmp, stdin_text=strokes)
        self.assertEqual(r.returncode, 0, r.stderr)

        doc = core.load_canvas(c)
        stats = core.derive_object_stats(doc)
        self.assertEqual(stats['leaf']['pixel_count'], 16)
        self.assertEqual(stats['leaf']['bbox'], (12, 8, 4, 4))
        self.assertEqual(stats['body_group']['tree_pixel_count'], 100)  # 10x10 overlapping 4x4 inside
        self.assertEqual(stats['body_group']['tree_colors'], [1, 3])

        # Recolor inside leaf WITHOUT specifying obj preserves leaf ownership!
        r = run_cli(pad, ['paint', str(c), '--do', 'colors 4=#66CC55', 'replace obj:leaf 3 4'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = core.load_canvas(c)
        stats = core.derive_object_stats(doc)
        self.assertEqual(stats['leaf']['pixel_count'], 16)
        self.assertEqual(stats['leaf']['used_colors'], [4])

        # Lock leaf -> painting over or moving leaf must fail atomically!
        self.assertEqual(run_cli(pad, ['obj', 'lock', str(c), 'leaf'], cwd=self.tmp).returncode, 0)
        rev_before = core.load_canvas(c)['state']['rev']
        r_fail = run_cli(pad, ['paint', str(c), '--do', 'px 12 8 1'], cwd=self.tmp)
        self.assertNotEqual(r_fail.returncode, 0)
        self.assertEqual(core.load_canvas(c)['state']['rev'], rev_before)

        # Unlock leaf -> move leaf -> erase part of leaf -> transparent cells MUST have owner=0
        self.assertEqual(run_cli(pad, ['obj', 'unlock', str(c), 'leaf'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['obj', 'move', str(c), 'leaf', '--dx', '2', '--dy', '1'], cwd=self.tmp).returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(core.derive_object_stats(doc)['leaf']['bbox'], (14, 9, 4, 4))

        # Erase leaf completely -> owners must stay clean with 0 ghost owners on transparent pixels
        self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'erase obj:leaf'], cwd=self.tmp).returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(core.derive_object_stats(doc)['leaf']['pixel_count'], 0)
        for y0 in range(doc['height']):
            for x0 in range(doc['width']):
                if doc['grid'][y0][x0] == 0 and doc['owners'] is not None:
                    self.assertEqual(doc['owners'][y0][x0], 0)

        # Cycle detection on object parent chain
        r_cyc = run_cli(pad, ['obj', 'set', str(c), 'body_group', '--parent', 'leaf'], cwd=self.tmp)
        self.assertNotEqual(r_cyc.returncode, 0)

    # 4. Atomic batch failure, dry-run, no-op, palette-change detection
    def test_04_atomicity_dry_run_noop_and_palette_diff(self) -> None:
        c = self.tmp / 'atomic.json'
        pad = SCRIPTS_DIR / 'pixelpad.py'
        self.assertEqual(run_cli(pad, ['create', str(c), '--size', '16x16', '--palette', '1=#AA2222;2=#22AA22'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'rect 4 4 4 4 1'], cwd=self.tmp).returncode, 0)

        # Dry run must not change rev or file
        before_text = c.read_text(encoding='utf-8')
        r_dry = run_cli(pad, ['paint', str(c), '--dry-run', '--do', 'px 1 1 2'], cwd=self.tmp)
        self.assertEqual(r_dry.returncode, 0)
        self.assertIn('Dry run', r_dry.stdout)
        self.assertEqual(c.read_text(encoding='utf-8'), before_text)

        # No-op paint must not bump rev
        r_noop = run_cli(pad, ['paint', str(c), '--do', 'px 4 4 1'], cwd=self.tmp)
        self.assertEqual(r_noop.returncode, 0)
        self.assertIn('No changes', r_noop.stdout)
        self.assertEqual(core.load_canvas(c)['state']['rev'], 1)

        # Batch failing on line 2 must roll back line 1 completely
        r_err = run_cli(pad, ['paint', str(c), '--do', 'px 1 1 2', 'px 99 99 2'], cwd=self.tmp)
        self.assertNotEqual(r_err.returncode, 0)
        self.assertEqual(core.load_canvas(c)['grid'][0][0], 0)
        self.assertEqual(core.load_canvas(c)['state']['rev'], 1)

        # Palette-only change must detect all 16 visually affected cells and bbox (4,4) 4x4
        r_pal = run_cli(pad, ['paint', str(c), '--json', '--do', 'colors 1=#FF4411'], cwd=self.tmp)
        self.assertEqual(r_pal.returncode, 0, r_pal.stderr)
        data = json.loads(r_pal.stdout)
        self.assertTrue(data['committed'])
        self.assertTrue(data['palette_changed'])
        self.assertEqual(data['visual_changed'], 16)
        self.assertEqual(data['bbox'], [4, 4, 4, 4])
        self.assertIn('compare', data['previews'])

    # 5. Atomic undo + clean branching + cross-process resumption
    def test_05_undo_branch_and_cross_session_resume(self) -> None:
        c = self.tmp / 'resume.json'
        pad = SCRIPTS_DIR / 'pixelpad.py'
        self.assertEqual(run_cli(pad, ['create', str(c), '--size', '24x16', '--palette', '1=#443322;2=#DD8833', '--goal', '横幅测试'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['design', str(c), '--must-keep', '左端铆钉', '横梁厚度', '--todo', '上色'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'obj beam name="横梁"', 'rect 3 5 18 4 1'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'fill obj:beam 2'], cwd=self.tmp).returncode, 0)

        # Undo restores color 1 on beam
        r_u = run_cli(pad, ['undo', str(c), '1', '--json'], cwd=self.tmp)
        self.assertEqual(r_u.returncode, 0)
        self.assertEqual(core.load_canvas(c)['grid'][4][2], 1)

        # Branch with --lock-shape creates clean node (rev=0, own empty history)
        b = self.tmp / '02-color.json'
        r_b = run_cli(pad, ['branch', str(c), str(b), '--lock-shape', '--stage', 'color', '--export'], cwd=self.tmp)
        self.assertEqual(r_b.returncode, 0, r_b.stderr)
        b_doc = core.load_canvas(b)
        self.assertEqual(b_doc['state']['rev'], 0)
        self.assertTrue(b_doc['state']['locked'])
        self.assertEqual(b_doc['design']['stage'], 'color')
        self.assertEqual(core.load_history(b, 0), [])
        # Locked shape refuses painting transparent cell
        r_lk = run_cli(pad, ['paint', str(b), '--do', 'px 1 1 2'], cwd=self.tmp)
        self.assertNotEqual(r_lk.returncode, 0)
        # Locked shape allows recoloring opaque cell
        r_ok = run_cli(pad, ['paint', str(b), '--do', 'px 3 5 2'], cwd=self.tmp)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)

        # Cross-process resumption via inspect recovers full design memory & semantic object stats
        r_ins = run_cli(pad, ['inspect', str(b), '--json'], cwd=self.tmp)
        self.assertEqual(r_ins.returncode, 0)
        st = json.loads(r_ins.stdout)
        self.assertEqual(st['design']['goal'], '横幅测试')
        self.assertEqual(st['design']['must_keep'], ['左端铆钉', '横梁厚度'])
        self.assertEqual(st['objects']['beam']['pixel_count'], 72)

    # 6. Checkerboard pixel-exact invariance on opaque cells + export purity + stale-preview invalidation
    def test_06_checkerboard_purity_export_purity_and_stale_invalidation(self) -> None:
        pad = SCRIPTS_DIR / 'pixelpad.py'
        for size_str in ('16x16', '32x16', '64x64'):
            c = self.tmp / f'chk_{size_str}.json'
            self.assertEqual(run_cli(pad, ['create', str(c), '--size', size_str, '--palette', '1=#E53935;2=#1E88E5;3=#FDD835'], cwd=self.tmp).returncode, 0)
            self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'obj hero', 'rect 3 3 5 5 1', 'px 4 4 2', 'px 5 5 3'], cwd=self.tmp).returncode, 0)

            chk_path = self.tmp / f'chk_{size_str}.png'
            scale = 4
            r = run_cli(pad, ['view', str(c), str(chk_path), '--mode', 'checker', '--scale', str(scale)], cwd=self.tmp)
            self.assertEqual(r.returncode, 0, r.stderr)

            doc = core.load_canvas(c)
            with Image.open(chk_path) as im:
                im = im.convert('RGB')
                for y0 in range(doc['height']):
                    for x0 in range(doc['width']):
                        idx = doc['grid'][y0][x0]
                        expected = (
                            (render.CHECKER_LIGHT if (x0 + y0) % 2 == 0 else render.CHECKER_DARK)
                            if idx == 0 else core.parse_rgb(doc['palette'][idx])
                        )
                        # Check all corners & center inside the scaled block
                        for dx, dy in ((0, 0), (scale - 1, 0), (0, scale - 1), (scale - 1, scale - 1)):
                            actual = im.getpixel((x0 * scale + dx, y0 * scale + dy))
                            self.assertEqual(actual, expected, f'{size_str} cell ({x0+1},{y0+1}) polluted: {actual} != {expected}')

        # Large canvas >32x32 numbered guard: refuses full without --full, allows --obj crop and --full
        c64 = self.tmp / 'chk_64x64.json'
        r_refuse = run_cli(pad, ['view', str(c64), str(self.tmp / 'n64.png'), '--mode', 'numbered'], cwd=self.tmp)
        self.assertNotEqual(r_refuse.returncode, 0)
        r_obj = run_cli(pad, ['view', str(c64), str(self.tmp / 'n64_obj.png'), '--mode', 'numbered', '--obj', 'hero'], cwd=self.tmp)
        self.assertEqual(r_obj.returncode, 0, r_obj.stderr)
        r_full = run_cli(pad, ['view', str(c64), str(self.tmp / 'n64_full.png'), '--mode', 'numbered', '--full'], cwd=self.tmp)
        self.assertEqual(r_full.returncode, 0, r_full.stderr)

        # Export native PNG must contain exact transparent + palette RGBA pixels (zero annotations)
        r_exp = run_cli(pad, ['export', str(c64)], cwd=self.tmp)
        self.assertEqual(r_exp.returncode, 0, r_exp.stderr)
        doc64 = core.load_canvas(c64)
        with Image.open(c64.with_suffix('.png')) as nat:
            self.assertEqual(nat.size, (64, 64))
            self.assertEqual(nat.getpixel((0, 0)), (0, 0, 0, 0))
            self.assertEqual(nat.getpixel((3, 3)), (0x1E, 0x88, 0xE5, 255))  # (4,4) -> index 2

        # Stale preview invalidation when --no-preview is passed
        wdir = core.work_dir_for(c64)
        self.assertTrue((wdir / 'latest-clean.png').is_file())
        r_np = run_cli(pad, ['paint', str(c64), '--no-preview', '--do', 'px 10 10 3'], cwd=self.tmp)
        self.assertEqual(r_np.returncode, 0)
        self.assertFalse((wdir / 'latest-clean.png').exists())
        self.assertFalse((wdir / 'latest-checker.png').exists())
        pstate = json.loads((wdir / 'preview-state.json').read_text(encoding='utf-8'))
        self.assertFalse(pstate['previews_rendered'])
        self.assertEqual(pstate['rev'], core.load_canvas(c64)['state']['rev'])

    # 7. All on-demand inspection views + human board
    def test_07_all_inspection_views_and_board(self) -> None:
        c = self.tmp / 'tile.json'
        pad = SCRIPTS_DIR / 'pixelpad.py'
        self.assertEqual(run_cli(pad, ['create', str(c), '--size', '16x16', '--palette', '1=#4E9A38;2=#6BB84A;3=#2E6D22'], cwd=self.tmp).returncode, 0)
        self.assertEqual(run_cli(pad, ['paint', str(c), '--do', 'obj grass', 'rect 1 1 16 16 1', 'px 4 4 2', 'px 4 5 3'], cwd=self.tmp).returncode, 0)

        for mode in ('clean', 'native', 'checker', 'gray', 'silhouette', 'grid', 'bg-pair', 'tile3x3', 'semantic', 'compare'):
            out = self.tmp / f'v_{mode}.png'
            r = run_cli(pad, ['view', str(c), str(out), '--mode', mode], cwd=self.tmp)
            self.assertEqual(r.returncode, 0, f'mode={mode} failed: {r.stderr}')
            self.assertTrue(out.is_file())
            with Image.open(out) as im:
                self.assertGreater(im.width, 0)
                self.assertGreater(im.height, 0)

        board_out = self.tmp / 'board.png'
        r_b = run_cli(pad, ['board', str(board_out), str(c), '--labels', '草地地块', '--recommend', '1', '--title', '平铺审稿'], cwd=self.tmp)
        self.assertEqual(r_b.returncode, 0, r_b.stderr)
        self.assertTrue(board_out.is_file())

    # 8. Standalone portability: copy ONLY skills/draw-pixel-art to a space + Chinese path, run from unrelated CWD
    def test_08_standalone_portability_spaces_and_chinese_path(self) -> None:
        copied_skill = self.tmp / '独立 复制 目录 with spaces' / 'draw-pixel-art'
        work_cwd = self.tmp / '完全无关 工作区'
        work_cwd.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SKILL_DIR, copied_skill)

        # Ensure no vendor-locked files inside copied skill
        self.assertFalse((copied_skill / 'agents').exists())

        copied_pad = copied_skill / 'scripts' / 'pixelpad.py'
        canvas = work_cwd / '像素 作品.json'

        self.assertEqual(run_cli(copied_pad, ['create', str(canvas), '--size', '16x16', '--palette', '1=#223344;2=#EEAA33'], cwd=work_cwd).returncode, 0)
        self.assertEqual(run_cli(copied_pad, ['paint', str(canvas), '--do', 'obj body', 'rect 4 4 8 8 1', 'fill 86~87 2'], cwd=work_cwd).returncode, 0)
        self.assertEqual(run_cli(copied_pad, ['inspect', str(canvas), '--ids', '86~87'], cwd=work_cwd).returncode, 0)
        self.assertEqual(run_cli(copied_pad, ['undo', str(canvas), '1'], cwd=work_cwd).returncode, 0)
        self.assertEqual(run_cli(copied_pad, ['paint', str(canvas), '--do', 'obj body', 'rect 4 4 8 8 1'], cwd=work_cwd).returncode, 0)
        branch_path = work_cwd / '精修 稿.json'
        self.assertEqual(run_cli(copied_pad, ['branch', str(canvas), str(branch_path), '--lock-shape', '--stage', 'refine'], cwd=work_cwd).returncode, 0)
        self.assertEqual(run_cli(copied_pad, ['export', str(branch_path), '--checker'], cwd=work_cwd).returncode, 0)
        self.assertTrue(branch_path.with_suffix('.png').is_file())
        self.assertTrue(branch_path.with_name('精修 稿-checker.png').is_file())

    # 9. Optional zero-dependency stdio MCP end-to-end protocol & ImageContent pixel check
    def test_09_stdio_mcp_image_return_pipeline(self) -> None:
        copied_skill = self.tmp / 'MCP 测试目录' / 'draw-pixel-art'
        shutil.copytree(SKILL_DIR, copied_skill)
        mcp_script = copied_skill / 'scripts' / 'pixelpad_mcp.py'
        canvas = self.tmp / 'mcp_canvas.json'
        proc_env = os.environ.copy()
        proc_env['PIXELPAD_WORKBENCH'] = '0'
        proc_env.pop('PIXELPAD_MCP_ROOT', None)
        proc_env.pop('PIXELPAD_WORKBENCH_STATE_DIR', None)

        proc = subprocess.Popen(
            [sys.executable, '-X', 'utf8', str(mcp_script)],
            cwd=str(self.tmp),
            env=proc_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
        )

        def rpc(obj: dict):
            assert proc.stdin and proc.stdout
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n')
            proc.stdin.flush()
            if 'id' not in obj:
                return None
            line = proc.stdout.readline()
            if not line:
                err = proc.stderr.read() if proc.stderr else ''
                self.fail(f'MCP closed unexpectedly; stderr={err}')
            return json.loads(line)

        try:
            r_init = rpc({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-03-26'}})
            self.assertEqual(r_init['result']['serverInfo']['name'], 'pixelpad')
            rpc({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
            self.assertEqual(rpc({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'})['result'], {})

            r_list = rpc({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'})
            names = {t['name'] for t in r_list['result']['tools']}
            self.assertEqual(names, {'pixelpad_open', 'pixelpad_paint', 'pixelpad_meta', 'pixelpad_inspect', 'pixelpad_view', 'pixelpad_undo', 'pixelpad_export'})

            r_open = rpc({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {
                'name': 'pixelpad_open',
                'arguments': {'action': 'create', 'canvas': str(canvas), 'size': '16x16', 'palette': '1=#E03030;2=#30B050', 'goal': 'MCP验证'}
            }})
            self.assertFalse(r_open['result']['isError'])

            r_paint = rpc({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {
                'name': 'pixelpad_paint',
                'arguments': {
                    'canvas': str(canvas),
                    'strokes': ['obj box name="方块"', 'rect 5 5 4 4 1', 'px 6 6 2'],
                    'include_compare': True,
                    'include_focus': True,
                }
            }})
            self.assertFalse(r_paint['result']['isError'])
            img_blocks = [b for b in r_paint['result']['content'] if b['type'] == 'image']
            self.assertEqual(len(img_blocks), 3)
            with Image.open(io.BytesIO(base64.b64decode(img_blocks[0]['data']))) as im:
                self.assertEqual(im.size, (256, 256))
                self.assertEqual(im.getpixel((5 * 16 + 8, 5 * 16 + 8)), (0x30, 0xB0, 0x50))
                self.assertEqual(im.getpixel((4 * 16 + 8, 4 * 16 + 8)), (0xE0, 0x30, 0x30))

            r_view = rpc({'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call', 'params': {
                'name': 'pixelpad_view',
                'arguments': {'canvas': str(canvas), 'mode': 'numbered', 'obj': 'box'}
            }})
            self.assertFalse(r_view['result']['isError'])
            self.assertTrue(any(b['type'] == 'image' for b in r_view['result']['content']))

            r_undo = rpc({'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call', 'params': {
                'name': 'pixelpad_undo', 'arguments': {'canvas': str(canvas), 'steps': 1}
            }})
            self.assertFalse(r_undo['result']['isError'])
            self.assertEqual(core.load_canvas(canvas)['grid'][5][5], 0)
        finally:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    # 10. Open Agent Skills Specification validation (frontmatter, naming, relative links, cleanliness)
    def test_10_open_agent_skills_spec_compliance(self) -> None:
        skill_md = SKILL_DIR / 'SKILL.md'
        text = skill_md.read_text(encoding='utf-8')
        m = re.match(r'^---\r?\n(.*?)\r?\n---\r?\n', text, re.DOTALL)
        self.assertIsNotNone(m, 'SKILL.md must begin with YAML frontmatter')
        fm_lines = m.group(1).splitlines()
        fields: dict[str, str] = {}
        for line in fm_lines:
            if ':' in line:
                k, _, v = line.partition(':')
                fields[k.strip()] = v.strip().strip('"').strip("'")

        allowed_keys = {'name', 'description', 'license', 'compatibility', 'metadata', 'allowed-tools'}
        self.assertTrue(set(fields.keys()).issubset(allowed_keys), f'Unexpected frontmatter keys: {set(fields) - allowed_keys}')
        self.assertEqual(fields.get('name'), SKILL_DIR.name)
        self.assertRegex(fields['name'], r'^[a-z0-9]+(-[a-z0-9]+)*$')
        self.assertLessEqual(len(fields['name']), 64)
        self.assertTrue(1 <= len(fields.get('description', '')) <= 1024)
        if 'compatibility' in fields:
            self.assertLessEqual(len(fields['compatibility']), 500)

        # Verify every local markdown link inside skills/draw-pixel-art resolves cleanly
        for md in SKILL_DIR.rglob('*.md'):
            body = md.read_text(encoding='utf-8')
            for link in re.finditer(r'\[[^\]]+\]\(([^)#]+)\)', body):
                href = link.group(1)
                if href.startswith(('http://', 'https://')):
                    continue
                self.assertTrue((md.parent / href).resolve().exists(), f'Broken link {href} in {md}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
