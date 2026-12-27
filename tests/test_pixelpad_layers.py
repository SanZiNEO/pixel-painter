"""Tests for pixelpad/3 true layers, archive, locking, and concurrency."""
from __future__ import annotations

import io
import json
import os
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
    proc_env.pop('PIXELPAD_ARCHIVE_DIR', None)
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
        timeout=60,
    )


class TestPixelPadLayers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='pixelpad_layers_test_'))
        self.pad = SCRIPTS_DIR / 'pixelpad.py'
        self.palette = '1=#FF0000;2=#00FF00;3=#0000FF;4=#FFFF00'

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def create(self, name='c.json', *, layered=True, size='16x16') -> Path:
        c = self.tmp / name
        args = ['create', str(c), '--size', size, '--palette', self.palette]
        if layered:
            args.append('--layers')
        r = run_cli(self.pad, args, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return c

    def paint(self, c: Path, *strokes: str, no_preview=True, env=None):
        args = ['paint', str(c), '--do', *strokes]
        if no_preview:
            args.append('--no-preview')
        return run_cli(self.pad, args, cwd=self.tmp, env=env)

    def test_01_layered_canvas_transparency_move_hide_order_and_export(self) -> None:
        c = self.create('layers.json', layered=True, size='8x8')
        raw = json.loads(c.read_text(encoding='utf-8'))
        self.assertEqual(raw['format'], 'pixelpad/3')
        self.assertNotIn('grid', raw)
        self.assertNotIn('owners', raw)
        self.assertEqual([l['id'] for l in raw['layers']], ['base'])

        r = self.paint(c, 'obj box', 'rect 2 2 4 4 1')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.paint(c, 'layer top', 'obj dot', 'rect 3 3 2 2 2')
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = core.load_canvas(c)
        self.assertEqual(doc['format'], 'pixelpad/3')
        self.assertEqual([x['id'] for x in core.layer_summaries(doc)], ['base', 'top'])
        self.assertTrue(all({'id', 'visible', 'locked'} <= set(x) for x in core.layer_summaries(doc)))
        self.assertEqual(core.composite_grid(doc)[2], [0, 1, 2, 2, 1, 0, 0, 0])

        # Hide/show top layer: base pixels and owners must stay intact.
        base_before = [row[:] for row in doc['layers'][0]['grid']]
        base_owners_before = [row[:] for row in doc['layers'][0]['owners']]
        self.assertEqual(self.paint(c, 'layer hide top').returncode, 0)
        doc = core.load_canvas(c)
        self.assertFalse(core.layer_summaries(doc)[1]['visible'])
        self.assertEqual(core.composite_grid(doc)[2], [0, 1, 1, 1, 1, 0, 0, 0])
        self.assertEqual(self.paint(c, 'layer show top').returncode, 0)
        self.assertEqual(core.composite_grid(core.load_canvas(c))[2], [0, 1, 2, 2, 1, 0, 0, 0])

        # Moving the top layer does not destroy base pixels/ownership beneath it.
        self.assertEqual(self.paint(c, 'layer move top 2 0').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(core.composite_grid(doc)[2], [0, 1, 1, 1, 2, 2, 0, 0])
        self.assertEqual(doc['layers'][0]['grid'], base_before)
        self.assertEqual(doc['layers'][0]['owners'], base_owners_before)

        # Erasing a top pixel reveals the lower layer (no hole).
        # Cell ID 21 = (y=3, x=5) 1-based = moved top-layer pixel over base.
        self.assertEqual(self.paint(c, 'layer top', 'erase 21').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(core.composite_grid(doc)[2][4], 1)
        self.assertEqual(core.composite_grid(doc)[2][5], 2)
        self.assertEqual(doc['layers'][0]['grid'][2][4], 1)
        # Undo erases only the top erase (restores top pixel).
        self.assertEqual(run_cli(self.pad, ['undo', str(c), '1', '--no-preview'], cwd=self.tmp).returncode, 0)
        self.assertEqual(core.composite_grid(core.load_canvas(c))[2][4], 2)

        # Reordering changes which opaque layer wins.
        self.assertEqual(self.paint(c, 'layer order top 0').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual([x['id'] for x in core.layer_summaries(doc)], ['top', 'base'])
        self.assertEqual(core.composite_grid(doc)[2], [0, 1, 1, 1, 1, 2, 0, 0])
        self.assertEqual(self.paint(c, 'layer order top 1').returncode, 0)

        # Export must be the flattened visible composite.
        self.assertEqual(run_cli(self.pad, ['export', str(c), '--scale', '2'], cwd=self.tmp).returncode, 0)
        img = Image.open(self.tmp / 'layers.png').convert('RGBA')
        self.assertEqual(img.getpixel((4, 2)), (0, 255, 0, 255))  # top green at x=4,y=2 (0-based)
        self.assertEqual(img.getpixel((1, 1)), (255, 0, 0, 255))  # base red

    def test_02_default_v2_single_layer_and_undo_upgrade(self) -> None:
        c = self.create('flat.json', layered=False, size='8x8')
        raw = json.loads(c.read_text(encoding='utf-8'))
        self.assertEqual(raw['format'], 'pixelpad/2')
        self.assertEqual(core.layer_summaries(raw), [{
            'id': 'base', 'name': 'base', 'visible': True, 'locked': False, 'index': 0, 'pixel_count': 0,
        }])
        r = self.paint(c, 'obj box', 'rect 2 2 3 3 1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(core.load_canvas(c)['format'], 'pixelpad/2')
        # Explicit switch to the implicit base layer is a no-op and keeps v2.
        before = c.read_text(encoding='utf-8')
        r = self.paint(c, 'layer base')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('No changes', r.stdout)
        self.assertEqual(c.read_text(encoding='utf-8'), before)
        # Creating a real layer upgrades atomically to v3; undo restores v2.
        r = self.paint(c, 'layer top', 'rect 3 3 2 2 2')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(core.load_canvas(c)['format'], 'pixelpad/3')
        r = run_cli(self.pad, ['undo', str(c), '1', '--no-preview'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = core.load_canvas(c)
        self.assertEqual(doc['format'], 'pixelpad/2')
        self.assertIn('grid', doc)
        self.assertNotIn('layers', doc)
        self.assertEqual(doc['grid'][2][2], 1)

    def test_03_layer_and_shape_locks(self) -> None:
        c = self.create('locks.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'layer base', 'obj box', 'rect 2 2 4 4 1').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'obj dot', 'rect 3 3 2 2 2').returncode, 0)
        doc = core.load_canvas(c)
        rev = doc['state']['rev']

        # Locked layer rejects pixel edits, moves, reorders, but hide/show still works.
        self.assertEqual(self.paint(c, 'layer lock top').returncode, 0)
        rev = core.load_canvas(c)['state']['rev']
        r = self.paint(c, 'layer top', 'px 1 1 3')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('locked', r.stderr)
        self.assertEqual(core.load_canvas(c)['state']['rev'], rev)
        self.assertNotEqual(self.paint(c, 'layer move top 1 0').returncode, 0)
        self.assertNotEqual(self.paint(c, 'layer order top 0').returncode, 0)
        self.assertEqual(core.load_canvas(c)['state']['rev'], rev)
        # hide/show are allowed on a locked layer (visibility metadata, not pixel data).
        self.assertEqual(self.paint(c, 'layer hide top').returncode, 0)
        self.assertFalse(core.layer_summaries(core.load_canvas(c))[1]['visible'])
        self.assertEqual(self.paint(c, 'layer show top').returncode, 0)
        self.assertEqual(self.paint(c, 'layer unlock top').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'px 1 1 3').returncode, 0)

        # Shape lock protects composite opacity, not each layer independently.
        self.assertEqual(run_cli(self.pad, ['design', str(c), '--lock-shape'], cwd=self.tmp).returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'px 3 3 4').returncode, 0)  # opaque over opaque is recolor
        r = self.paint(c, 'layer top', 'px 8 8 3')  # adds opacity where composite was transparent
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Shape locked', r.stderr)
        # Erasing top over opaque base keeps composite opacity -> allowed, reveals base.
        doc = core.load_canvas(c)
        opaque_cell = next((x, y) for y in range(8) for x in range(8)
                           if doc['layers'][1]['grid'][y][x] != 0 and doc['layers'][0]['grid'][y][x] != 0)
        cell_id = opaque_cell[1] * 8 + opaque_cell[0] + 1
        self.assertEqual(self.paint(c, 'layer top', f"erase {cell_id}").returncode, 0)
        self.assertEqual(core.load_canvas(c)['layers'][0]['grid'][opaque_cell[1]][opaque_cell[0]], 1)
        # Moving a layer changes composite positions -> rejected by shape lock.
        self.assertNotEqual(self.paint(c, 'layer move top 1 0').returncode, 0)

    def test_04_atomic_batches_invalid_params_and_noops(self) -> None:
        c = self.create('atomic.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'layer base', 'obj box', 'rect 2 2 3 3 1').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'obj dot', 'rect 3 3 2 2 2').returncode, 0)
        before_bytes = c.read_bytes()
        before_rev = core.load_canvas(c)['state']['rev']
        hist_before = (self.tmp / '_pixelpad' / 'atomic' / 'history.json').read_bytes()
        # Mid-batch failure (line 4 out of bounds) must not touch file, history or preview.
        r = self.paint(c, 'layer newlayer', 'rect 1 1 2 2 3', 'layer top', 'px 99 99 1')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Line 4', r.stderr)
        self.assertEqual(c.read_bytes(), before_bytes)
        self.assertEqual((self.tmp / '_pixelpad' / 'atomic' / 'history.json').read_bytes(), hist_before)
        self.assertEqual(core.load_canvas(c)['state']['rev'], before_rev)
        self.assertEqual([x['id'] for x in core.layer_summaries(core.load_canvas(c))], ['base', 'top'])

        # Clear error cases, all without changing the canvas.
        cases = [
            (['layer move top 99 0'], 'outside'),
            (['layer move top 1'], 'Usage'),
            (['layer order top 9'], 'out of range'),
            (['layer hide'], 'requires a layer ID'),
            (['layer order'], 'requires a layer ID'),
            (['layer move nope 1 0'], 'Unknown layer'),
            (['layer move Move 1 0'], 'Invalid layer ID'),
            (['layer Bad!'], 'Invalid layer ID'),
            (['px 9 9 1'], 'outside'),
            (['layer top', 'px 99 1 1'], 'outside'),
        ]
        for strokes, expected in cases:
            r = self.paint(c, *strokes)
            self.assertNotEqual(r.returncode, 0, strokes)
            self.assertIn(expected, r.stderr, strokes)
            self.assertEqual(c.read_bytes(), before_bytes, strokes)

        # No-op paint must not bump revision.
        r = self.paint(c, 'layer top', 'px 3 3 2')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('No changes', r.stdout)
        self.assertEqual(core.load_canvas(c)['state']['rev'], before_rev)

        # Empty batch through CLI is rejected; core returns no-op.
        r = run_cli(self.pad, ['paint', str(c), '--no-preview', '--do'], cwd=self.tmp)
        self.assertNotEqual(r.returncode, 0)
        res, _, _ = core.commit_strokes(c, [])
        self.assertFalse(res['committed'])

    def test_05_objects_across_layers_and_move(self) -> None:
        c = self.create('objects.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'layer base', 'obj hero', 'rect 2 2 3 3 1').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'obj hero', 'rect 2 2 2 2 2').returncode, 0)
        doc = core.load_canvas(c)
        stats = core.derive_object_stats(doc)
        self.assertEqual(stats['hero']['pixel_count'], 13)  # 9 in base + 4 in top
        self.assertEqual(stats['hero']['bbox'], (2, 2, 3, 3))
        # Recolor via object selector affects only the active layer, lower ownership stays.
        self.assertEqual(self.paint(c, 'layer top', 'replace obj:hero 2 3').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(doc['layers'][0]['grid'][2][2], 1)
        self.assertEqual(doc['layers'][1]['grid'][2][2], 3)
        self.assertEqual(doc['layers'][0]['owners'][2][2], doc['objects']['hero']['slot'])
        # CLI obj move moves the object across layers, keeping both layers' ownership aligned.
        r = run_cli(self.pad, ['obj', 'move', str(c), 'hero', '--dx', '1', '--dy', '1', '--no-preview'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = core.load_canvas(c)
        self.assertEqual(doc['layers'][0]['grid'][1][1], 0)
        self.assertEqual(doc['layers'][0]['grid'][2][2], 1)
        self.assertEqual(doc['layers'][1]['grid'][2][2], 3)
        # Erase obj on active layer only; other layer still owned.
        self.assertEqual(self.paint(c, 'layer top', 'erase obj:hero').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(core.derive_object_stats(doc)['hero']['pixel_count'], 9)
        self.assertEqual(core.derive_object_stats(doc)['hero']['bbox'], (3, 3, 3, 3))
        # Layer move carries owners with the layer.
        self.assertEqual(self.paint(c, 'layer move base 1 0').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(doc['layers'][0]['grid'][2][3], 1)
        self.assertEqual(doc['objects']['hero']['slot'], doc['layers'][0]['owners'][2][3])

    def test_06_archive_retention_collision_and_failure(self) -> None:
        archive = self.tmp / 'archive'
        env = {'PIXELPAD_ARCHIVE_DIR': str(archive)}
        c = self.tmp / 'dir1' / 'same.json'
        c.parent.mkdir()
        self.assertEqual(run_cli(self.pad, ['create', str(c), '--size', '8x8', '--palette', self.palette, '--no-preview'], cwd=self.tmp).returncode, 0)
        # 25 edits exceed the 20-step undo cap; archive must retain all 25.
        for i in range(25):
            r = self.paint(c, f'px {1 + i % 8} {1 + i // 8} 1', env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(core.load_canvas(c)['state']['rev'], 25)
        self.assertEqual(len(core.load_history(c, 25)), 20)
        snapshots = sorted(archive.rglob('snapshot.json'))
        previews = sorted(archive.rglob('preview.png'))
        metas = sorted(archive.rglob('meta.json'))
        self.assertEqual(len(snapshots), 25)
        self.assertEqual(len(previews), 25)
        self.assertEqual(len(metas), 25)
        for s in snapshots:
            payload = json.loads(s.read_text(encoding='utf-8'))
            self.assertEqual(payload['width'], 8)
            self.assertTrue((s.parent / 'meta.json').is_file())
            self.assertTrue((s.parent / 'preview.png').is_file())
        # Same filename in a different directory has a distinct key and does not overwrite.
        c2 = self.tmp / 'dir2' / 'same.json'
        c2.parent.mkdir()
        self.assertEqual(run_cli(self.pad, ['create', str(c2), '--size', '8x8', '--palette', self.palette, '--no-preview'], cwd=self.tmp).returncode, 0)
        self.assertEqual(self.paint(c2, 'px 1 1 2', env=env).returncode, 0)
        keys = sorted(p.name for p in archive.iterdir() if p.is_dir())
        self.assertEqual(len(keys), 2)
        self.assertEqual(len(list(archive.rglob('snapshot.json'))), 26)
        # Branch creates another key; source archive untouched.
        branch = self.tmp / 'branch.json'
        r = run_cli(self.pad, ['branch', str(c), str(branch), '--no-preview'], cwd=self.tmp, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.paint(branch, 'px 2 2 2', env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = sorted(p.name for p in archive.iterdir() if p.is_dir())
        self.assertEqual(len(keys), 3)
        self.assertEqual(len(list(archive.rglob('snapshot.json'))), 27)
        # Undo is archived too and does not overwrite older records.
        r = run_cli(self.pad, ['undo', str(branch), '1', '--no-preview'], cwd=self.tmp, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(list(archive.rglob('snapshot.json'))), 28)

        # Archive failure must be diagnosable and leave the canvas unchanged.
        bad = self.tmp / 'not-a-directory'
        bad.write_text('x', encoding='utf-8')
        before = c.read_bytes()
        r = self.paint(c, 'px 5 5 2', env={'PIXELPAD_ARCHIVE_DIR': str(bad)})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Archive write failed', r.stderr)
        self.assertEqual(c.read_bytes(), before)

    def test_07_concurrency_lock_and_expected_rev(self) -> None:
        c = self.create('race.json', layered=True, size='16x16')
        self.assertEqual(self.paint(c, 'px 15 15 1').returncode, 0)
        rev = core.load_canvas(c)['state']['rev']
        procs = []
        for stroke in ('px 1 1 2', 'px 2 2 3'):
            procs.append(subprocess.Popen(
                [sys.executable, '-X', 'utf8', str(self.pad), 'paint', str(c), '--no-preview',
                 '--do', stroke, '--expected-rev', str(rev)],
                cwd=str(self.tmp), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', env={**os.environ, 'PYTHONUTF8': '1'},
            ))
        results = []
        for p in procs:
            out, err = p.communicate(timeout=60)
            results.append((p.returncode, out, err))
        rc = sorted(r[0] for r in results)
        self.assertEqual(rc, [0, 1], results)
        self.assertIn('Stale revision', ''.join(r[2] for r in results))
        doc = core.load_canvas(c)
        self.assertEqual(doc['state']['rev'], rev + 1)
        comp = core.composite_grid(doc)
        self.assertEqual((comp[0][0] == 2) + (comp[1][1] == 3), 1)
        self.assertEqual(comp[14][14], 1)

        # Without expected_rev both writers serialize; neither edit is lost.
        c2 = self.create('race2.json', layered=True, size='16x16')
        baseline = core.load_canvas(c2)['state']['rev']
        procs = []
        for stroke in ('px 1 1 2', 'px 2 2 3'):
            procs.append(subprocess.Popen(
                [sys.executable, '-X', 'utf8', str(self.pad), 'paint', str(c2), '--no-preview', '--do', stroke],
                cwd=str(self.tmp), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', env={**os.environ, 'PYTHONUTF8': '1'},
            ))
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
        doc = core.load_canvas(c2)
        self.assertEqual(doc['state']['rev'], baseline + 2)
        comp = core.composite_grid(doc)
        self.assertEqual(comp[0][0], 2)
        self.assertEqual(comp[1][1], 3)
        self.assertEqual(len(core.load_history(c2, doc['state']['rev'])), 2)

    def test_08_board_shows_all_used_colours_and_wraps(self) -> None:
        for count in (30, 100):
            palette_spec = ';'.join(f'{i}=#{i:02x}{255 - i:02x}00' for i in range(1, count + 1))
            doc = core.create_canvas('128x16', palette_spec, layered=True)
            for i in range(count):
                doc['layers'][0]['grid'][0][i] = i + 1
            core.validate_canvas(doc)
            img = render.render_board_image([('many', doc)])
            rgb = img.convert('RGB')
            used = count
            sw_w = max(3, min(12, 180 // used))
            per_row = max(1, 180 // sw_w)
            expected_rows = (used + per_row - 1) // per_row
            swatch_top = 46 + 18 + 272
            found: list[int] = []
            for row in range(expected_rows):
                y = swatch_top + row * 13 + 6
                x = 32  # pad + 14
                for i in range(min(per_row, used - row * per_row)):
                    rgb_col = rgb.getpixel((x + i * sw_w + 1, y))
                    found.append(rgb_col)
            self.assertEqual(len(found), used)
            self.assertEqual(len(set(found)), used, f'expected every one of {used} used colours to have a swatch')
            self.assertGreaterEqual(rgb.height, 46 + 18 + 272 + expected_rows * 13 + 44 + 18)

    def test_09_inspect_reports_layers_and_validate_rejects_dual_authority(self) -> None:
        c = self.create('inspect.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'layer base', 'rect 2 2 2 2 1').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'rect 3 3 2 2 2').returncode, 0)
        r = run_cli(self.pad, ['inspect', str(c), '--json'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        st = json.loads(r.stdout)
        self.assertEqual([l['id'] for l in st['layers']], ['base', 'top'])
        self.assertEqual(st['format'], 'pixelpad/3')
        self.assertEqual(st['used_colors'], 2)
        # v3 must not carry a second authoritative grid/owners.
        raw = json.loads(c.read_text(encoding='utf-8'))
        raw['grid'] = [[0] * 8 for _ in range(8)]
        with self.assertRaisesRegex(ValueError, 'pixelpad/3 stores pixels'):
            core.validate_canvas(raw)
        raw = json.loads(c.read_text(encoding='utf-8'))
        raw['layers'][0]['grid'][0][0] = 99
        with self.assertRaisesRegex(ValueError, 'Unknown palette index'):
            core.validate_canvas(raw)
        raw = json.loads(c.read_text(encoding='utf-8'))
        raw['layers'][0]['id'] = 'move'
        with self.assertRaisesRegex(ValueError, 'Invalid layer ID'):
            core.validate_canvas(raw)
        raw = json.loads(c.read_text(encoding='utf-8'))
        raw['layers'].append(dict(raw['layers'][0]))
        with self.assertRaisesRegex(ValueError, 'Duplicate layer ID'):
            core.validate_canvas(raw)

    def test_10_board_layer_summaries_and_active_layer_default(self) -> None:
        # No `layer <id>` line on a multi-layer canvas targets the top layer by default.
        c = self.create('default_active.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'layer base', 'rect 2 2 2 2 1').returncode, 0)
        self.assertEqual(self.paint(c, 'layer top', 'rect 2 2 2 2 2').returncode, 0)
        # New batch without layer line paints top (top layer), leaving base intact.
        self.assertEqual(self.paint(c, 'px 1 1 3').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(doc['layers'][0]['grid'][0][0], 0)
        self.assertEqual(doc['layers'][1]['grid'][0][0], 3)
        # `layer <new>` creates a new top layer and switches to it in one batch.
        self.assertEqual(self.paint(c, 'layer third', 'px 5 5 4').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual([l['id'] for l in core.layer_summaries(doc)], ['base', 'top', 'third'])
        self.assertEqual(doc['layers'][2]['grid'][4][4], 4)
        # Layer summaries are JSON-serializable and bottom -> top.
        summaries = core.layer_summaries(doc)
        json.dumps(summaries)
        self.assertEqual([s['index'] for s in summaries], [0, 1, 2])

        # Switching active layer persists across batches until switched again.
        r = self.paint(c, 'layer base')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Committed', r.stdout)
        self.assertEqual(self.paint(c, 'px 7 7 1').returncode, 0)
        doc = core.load_canvas(c)
        self.assertEqual(doc['state']['active_layer'], 'base')
        self.assertEqual(doc['layers'][0]['grid'][6][6], 1)
        self.assertEqual(doc['layers'][2]['grid'][6][6], 0)

        # Branching a v3 canvas keeps layers, locks the copy if asked, and has clean history.
        branch = self.tmp / 'branch3.json'
        r = run_cli(self.pad, ['branch', str(c), str(branch), '--lock-shape', '--stage', 'color', '--no-preview'], cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        bdoc = core.load_canvas(branch)
        self.assertEqual(bdoc['format'], 'pixelpad/3')
        self.assertEqual([x['id'] for x in core.layer_summaries(bdoc)], ['base', 'top', 'third'])
        self.assertTrue(bdoc['state']['locked'])
        self.assertEqual(bdoc['state']['rev'], 0)
        self.assertEqual(core.load_history(branch, 0), [])

        # Layered auto-preview is the flattened composite and matches the latest revision.
        pv = self.create('preview.json', layered=True, size='8x8')
        self.assertEqual(self.paint(pv, 'layer top', 'rect 2 2 2 2 2', no_preview=False).returncode, 0)
        pdoc = core.load_canvas(pv)
        pstate = json.loads((self.tmp / '_pixelpad' / 'preview' / 'preview-state.json').read_text(encoding='utf-8'))
        self.assertEqual(pstate['rev'], pdoc['state']['rev'])
        self.assertTrue(pstate['previews_rendered'])
        pimg = Image.open(self.tmp / '_pixelpad' / 'preview' / 'latest-native.png').convert('RGBA')
        self.assertEqual(pimg.getpixel((1, 1)), (0, 255, 0, 255))
        self.assertEqual(pimg.getpixel((0, 0)), (0, 0, 0, 0))

    def test_11_history_write_failure_is_diagnosable_and_rolls_back(self) -> None:
        c = self.create('histfail.json', layered=True, size='8x8')
        self.assertEqual(self.paint(c, 'px 1 1 1').returncode, 0)
        hdir = self.tmp / '_pixelpad' / 'histfail'
        hpath = hdir / 'history.json'
        hpath.unlink()
        hpath.mkdir()  # make the sidecar path unwritable as a file
        before = c.read_bytes()
        rev = core.load_canvas(c)['state']['rev']
        r = self.paint(c, 'px 2 2 2')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('History write failed', r.stderr)
        self.assertEqual(c.read_bytes(), before)
        self.assertEqual(core.load_canvas(c)['state']['rev'], rev)


if __name__ == '__main__':
    unittest.main(verbosity=2)
