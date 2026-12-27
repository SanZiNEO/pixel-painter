"""Offline verification for PixelPad MCP structured JSON ops and layer workflow.

Runs with only the standard library + Pillow (no network, no user files):
- Pure JSON adapter lowering/validation tests (no core layer dependency).
- Real stdio MCP process tests: initialize, tools/list, structured multi-layer
  batches, layer move/order/hide/show/lock/unlock, expected_rev, atomic
  rollback, restart recovery, ImageContent previews and formal export.
- Work-root confinement tests for every path argument.

Layer integration tests are skipped with a clear reason while pixelpad_core
does not yet implement the layer stroke commands / layer_summaries contract.
"""

from __future__ import annotations

import base64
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
import pixelpad_ops as ops

LAYER_READY = ops.core_supports_layers()
LAYER_SKIP = 'pixelpad_core layer stroke commands / layer_summaries not ready yet (待联调)'


def _make_doc(width: int = 8, height: int = 8) -> dict:
    return core.create_canvas(f'{width}x{height}', '1=#112233;2=#AABBCC')


class TestOpsLowering(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = _make_doc()

    def test_groups_select_once_and_layer_management(self) -> None:
        tokens = ops.lower_ops([
            {'layer': 'bg', 'ops': [
                {'op': 'rect', 'x': 1, 'y': 1, 'w': 3, 'h': 2, 'index': 1},
                {'op': 'px', 'x': 2, 'y': 2, 'index': 2},
            ]},
            {'layer': 'fg', 'ops': [{'op': 'row', 'x': 1, 'y': 4, 'indices': [1, 2, 1]}]},
            {'layer': 'fg', 'ops': [{'op': 'layer_move', 'dx': 1, 'dy': -1}]},
            {'op': 'layer_order', 'id': 'fg', 'index': 0},
            {'op': 'layer_hide', 'layer': 'bg'},
            {'op': 'layer_show', 'id': 'bg'},
            {'op': 'layer_lock', 'id': 'fg'},
            {'op': 'layer_unlock', 'layer': 'fg'},
            {'op': 'layer', 'id': 'fg'},
            {'op': 'px', 'x': 1, 'y': 1, 'index': 1},
        ], doc=self.doc)
        self.assertEqual(tokens, [
            ['layer', 'bg'],
            ['rect', '1', '1', '3', '2', '1'],
            ['px', '2', '2', '2'],
            ['layer', 'fg'],
            ['row', '4', '1', '1', '2', '1'],
            ['layer', 'move', 'fg', '1', '-1'],
            ['layer', 'order', 'fg', '0'],
            ['layer', 'hide', 'bg'],
            ['layer', 'show', 'bg'],
            ['layer', 'lock', 'fg'],
            ['layer', 'unlock', 'fg'],
            ['layer', 'fg'],
            ['px', '1', '1', '1'],
        ])

    def test_layer_select_re_emits_after_management(self) -> None:
        tokens = ops.lower_ops([
            {'layer': 'a', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}]},
            {'op': 'layer_hide', 'id': 'b'},
            {'op': 'px', 'layer': 'a', 'x': 2, 'y': 1, 'index': 1},
            {'op': 'px', 'x': 3, 'y': 1, 'index': 1},
        ], doc=self.doc)
        self.assertEqual(tokens, [
            ['layer', 'a'],
            ['px', '1', '1', '1'],
            ['layer', 'hide', 'b'],
            ['layer', 'a'],
            ['px', '2', '1', '1'],
            ['px', '3', '1', '1'],
        ])

    def test_colors_sorted_and_extend_virtual_palette(self) -> None:
        tokens = ops.lower_ops([
            {'op': 'colors', 'values': {'4': '#445566', '2': '#aabbcc', '3': '#334455'}},
            {'layer': 'l', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 4}]},
        ], doc=self.doc)
        self.assertEqual(tokens[0], ['colors', '2=#AABBCC;3=#334455;4=#445566'])
        self.assertEqual(tokens[-1], ['px', '1', '1', '4'])

    def test_selectors_and_line_runs(self) -> None:
        tokens = ops.lower_ops([
            {'layer': 'l', 'ops': [
                {'op': 'fill', 'selector': {'cells': [1, 3, 9]}, 'index': 1},
                {'op': 'fill', 'selector': {'rect': [2, 2, 2, 2]}, 'index': 2},
                {'op': 'erase', 'selector': {'obj': 'box'}},
                {'op': 'replace', 'selector': {'tree': 'grp'}, 'from': 1, 'to': 2},
                {'op': 'assign', 'selector': {'color': 1}, 'id': 'box'},
                {'op': 'erase', 'selector': {'all': True}},
                {'op': 'erase', 'selector': {'unassigned': True}},
                {'op': 'col', 'x': 3, 'y': 1, 'runs': [{'index': 1, 'count': 2}, {'index': 2, 'count': 1}]},
            ]},
        ], doc=self.doc)
        self.assertEqual(tokens, [
            ['layer', 'l'],
            ['fill', '1,3,9', '1'],
            ['fill', '10~11,18~19', '2'],
            ['erase', 'obj:box'],
            ['replace', 'tree:grp', '1', '2'],
            ['assign', 'color:1', 'box'],
            ['erase', 'all'],
            ['erase', 'unassigned'],
            ['col', '3', '1', '1', '1', '2'],
        ])

    def test_obj_and_move_tokens(self) -> None:
        tokens = ops.lower_ops([
            {'op': 'obj', 'id': 'leaf_1', 'name': 'Leaf One', 'parent': None, 'kind': 'group', 'role': 'hero', 'z': 3, 'notes': 'a=b'},
            {'op': 'obj', 'id': 'leaf_2', 'parent': 'leaf_1', 'z': None},
            {'op': 'obj_none'},
            {'op': 'move', 'id': 'leaf_1', 'tree': True, 'dx': -1, 'dy': 2},
            {'op': 'move', 'id': 'leaf_2', 'dx': 1, 'dy': 0},
        ], doc=self.doc)
        self.assertEqual(tokens, [
            ['obj', 'leaf_1', 'name=Leaf One', 'role=hero', 'notes=a=b', 'parent=none', 'kind=group', 'z=3'],
            ['obj', 'leaf_2', 'parent=leaf_1', 'z=none'],
            ['obj', 'none'],
            ['move', 'tree:leaf_1', '-1', '2'],
            ['move', 'leaf_2', '1', '0'],
        ])

    def test_invalid_inputs_rejected(self) -> None:
        bad_batches = [
            [],
            ['not-an-object'],
            [{'op': 'nope'}],
            [{'op': 'px', 'x': 1, 'y': 1, 'index': 1, 'extra': 1}],
            [{'op': 'px', 'x': 1, 'y': 1, 'index': '1'}],
            [{'op': 'px', 'x': True, 'y': 1, 'index': 1}],
            [{'op': 'px', 'x': 9, 'y': 1, 'index': 1}],
            [{'op': 'px', 'x': 1, 'y': 1, 'index': 3}],
            [{'op': 'rect', 'x': 6, 'y': 6, 'w': 4, 'h': 1, 'index': 1}],
            [{'op': 'row', 'x': 6, 'y': 1, 'indices': [1, 1, 1, 1]}],
            [{'op': 'row', 'x': 1, 'y': 1, 'indices': [1], 'runs': [{'index': 1, 'count': 1}]}],
            [{'op': 'row', 'x': 1, 'y': 1, 'runs': [{'index': 1, 'count': 0}]}],
            [{'op': 'row', 'x': 1, 'y': 1, 'indices': []}],
            [{'op': 'fill', 'selector': {'cells': [0]}, 'index': 1}],
            [{'op': 'fill', 'selector': {'cells': '1,2'}, 'index': 1}],
            [{'op': 'fill', 'selector': {'cells': [1] * 65}, 'index': 1}],
            [{'op': 'fill', 'selector': {'cells': [1], 'all': True}, 'index': 1}],
            [{'op': 'fill', 'selector': {'rect': [7, 7, 3, 2]}, 'index': 1}],
            [{'op': 'fill', 'selector': {'color': 5}, 'index': 1}],
            [{'op': 'fill', 'selector': {'obj': 'Bad ID'}, 'index': 1}],
            [{'op': 'fill', 'selector': 'all', 'index': 1}],
            [{'op': 'erase', 'selector': {'all': False}}],
            [{'op': 'colors', 'values': {}}],
            [{'op': 'colors', 'values': {'0': '#112233'}}],
            [{'op': 'colors', 'values': {'5': '#556677'}}],
            [{'op': 'colors', 'values': {'1': '112233'}}],
            [{'op': 'colors', 'values': {'01': '#112233'}}],
            [{'layer': 'bg', 'ops': [{'op': 'px', 'layer': 'fg', 'x': 1, 'y': 1, 'index': 1}]}],
            [{'layer': 'bg', 'ops': [{'op': 'layer', 'id': 'fg'}]}],
            [{'layer': 'bg', 'ops': [{'op': 'layer_move', 'id': 'fg', 'dx': 1, 'dy': 0}]}],
            [{'op': 'layer_move', 'id': 'bg', 'layer': 'fg', 'dx': 1, 'dy': 0}],
            [{'op': 'layer_move', 'id': 'fg', 'dx': 0, 'dy': 0}],
            [{'op': 'layer_move', 'dx': 1, 'dy': 0}],
            [{'op': 'layer_order', 'id': 'fg', 'index': -1}],
            [{'op': 'layer', 'id': 'bad id'}],
            [{'op': 'layer', 'id': 7}],
            [{'op': 'layer', 'id': 'bg', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}]}],
            [{'layer': 'bg'}],
            [{'layer': 'bg', 'ops': []}],
            [{'layer': 'bg', 'ops': [{'layer': 'bg', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}]}]}],
            [{'op': 'obj', 'id': 'Bad'}],
            [{'op': 'obj', 'id': 'box', 'kind': 'bad'}],
            [{'op': 'assign', 'selector': {'all': True}, 'id': 'Bad'}],
            [{'op': 'move', 'id': 'box', 'dx': 0, 'dy': 0}],
            [{'op': 'move', 'id': 'box', 'tree': 'yes', 'dx': 1, 'dy': 0}],
        ]
        for batch in bad_batches:
            with self.subTest(batch=batch):
                with self.assertRaises(ValueError):
                    ops.lower_ops(batch, doc=self.doc)

    def test_layers_text_contract(self) -> None:
        text = ops.layers_text(self.doc)
        self.assertIsNotNone(text)
        self.assertIn('base', text)


class McpClient:
    def __init__(self, script: Path, cwd: Path, *, env_extra: dict[str, str] | None = None):
        env = os.environ.copy()
        env.pop('PIXELPAD_MCP_ROOT', None)
        env.pop('PIXELPAD_ARCHIVE_DIR', None)
        env['PYTHONUTF8'] = '1'
        env['PIXELPAD_WORKBENCH'] = '0'
        if env_extra:
            env.update(env_extra)
        self.cwd = cwd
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

    def _write(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict | None = None) -> None:
        msg: dict = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            msg['params'] = params
        self._write(msg)

    def request(self, method: str, params: dict | None = None):
        self._next_id += 1
        msg: dict = {'jsonrpc': '2.0', 'id': self._next_id, 'method': method}
        if params is not None:
            msg['params'] = params
        self._write(msg)
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            self.close()
            stderr = self.proc.stderr.read() if self.proc.stderr else ''
            raise AssertionError(f'MCP process closed unexpectedly; stderr={stderr}')
        return json.loads(line)

    def initialize(self) -> None:
        init = self.request('initialize', {'protocolVersion': '2025-03-26'})
        self_result = init['result']
        assert self_result['serverInfo']['name'] == 'pixelpad', init
        assert self_result['protocolVersion'] == '2025-03-26', init
        self.notify('notifications/initialized')
        assert self.request('ping')['result'] == {}

    def call(self, name: str, arguments: dict) -> dict:
        response = self.request('tools/call', {'name': name, 'arguments': arguments})
        if 'error' in response:
            raise AssertionError(f'JSON-RPC error: {response["error"]}')
        return response['result']

    def close(self) -> None:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream and not stream.closed:
                stream.close()


def _texts(result: dict) -> str:
    return '\n'.join(block['text'] for block in result['content'] if block['type'] == 'text')


def _images(result: dict) -> list[dict]:
    return [block for block in result['content'] if block['type'] == 'image']


class McpStdioTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._work_tmp = tempfile.TemporaryDirectory(prefix='pixelpad_ops_work_')
        self.work = Path(self._work_tmp.name).resolve()
        self._outside_tmp = tempfile.TemporaryDirectory(prefix='pixelpad_ops_outside_')
        self.outside = Path(self._outside_tmp.name).resolve()
        skill_copy = self.work / '技能 副本' / 'draw-pixel-art'
        shutil.copytree(SKILL_DIR, skill_copy)
        self.mcp_script = skill_copy / 'scripts' / 'pixelpad_mcp.py'
        self.client = self._start_client()
        self.client.initialize()

    def _start_client(self, *, cwd: Path | None = None, env_extra: dict[str, str] | None = None) -> McpClient:
        return McpClient(self.mcp_script, cwd or self.work, env_extra=env_extra)

    def tearDown(self) -> None:
        try:
            self.client.close()
        finally:
            self._work_tmp.cleanup()
            self._outside_tmp.cleanup()

    def decode_image(self, result: dict, index: int = 0) -> Image.Image:
        blocks = _images(result)
        self.assertGreater(len(blocks), index, f'Expected image block; content={result["content"]}')
        block = blocks[index]
        self.assertEqual(block['mimeType'], 'image/png')
        with Image.open(io.BytesIO(base64.b64decode(block['data']))) as im:
            im.load()
            return im.convert('RGBA').copy()

    def create_canvas(self, name: str = 'canvas.json', size: str = '16x16', palette: str = '1=#E03030;2=#30B050') -> Path:
        canvas = self.work / name
        res = self.client.call('pixelpad_open', {
            'action': 'create', 'canvas': str(canvas), 'size': size, 'palette': palette, 'goal': 'MCP ops 测试',
        })
        self.assertFalse(res['isError'], _texts(res))
        return canvas

    def pixel(self, im: Image.Image, x: int, y: int, scale: int = 1) -> tuple[int, int, int, int]:
        ox = (x - 1) * scale + (scale // 2 if scale > 1 else 0)
        oy = (y - 1) * scale + (scale // 2 if scale > 1 else 0)
        return im.getpixel((ox, oy))


class TestMcpStdioBasics(McpStdioTestBase):
    def test_initialize_tools_list_and_input_validation(self) -> None:
        listing = self.client.request('tools/list')['result']['tools']
        names = {tool['name'] for tool in listing}
        self.assertEqual(names, {
            'pixelpad_open', 'pixelpad_paint', 'pixelpad_meta', 'pixelpad_inspect',
            'pixelpad_view', 'pixelpad_undo', 'pixelpad_export',
        })
        by_name = {tool['name']: tool for tool in listing}
        paint_props = by_name['pixelpad_paint']['inputSchema']['properties']
        self.assertIn('ops', paint_props)
        self.assertIn('strokes', paint_props)
        self.assertIn('expected_rev', paint_props)
        self.assertEqual(paint_props['preview_mode']['enum'], ['checker', 'clean', 'none'])
        self.assertTrue(paint_props['preview_region']['description'])
        self.assertIn('none', by_name['pixelpad_open']['inputSchema']['properties']['preview_mode']['enum'])
        self.assertIn('none', by_name['pixelpad_undo']['inputSchema']['properties']['preview_mode']['enum'])
        self.assertIn('layers', by_name['pixelpad_inspect']['inputSchema']['properties']['mode']['enum'])

        canvas = self.create_canvas('validate.json', size='8x8')
        before = canvas.read_bytes()
        bad_calls = [
            {'canvas': str(canvas)},
            {'canvas': str(canvas), 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}], 'strokes': ['px 1 1 1']},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1', 42]},
            {'canvas': str(canvas), 'ops': 'not-a-list'},
            {'canvas': str(canvas), 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}], 'preview_mode': 'gif'},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'expected_rev': -1},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'expected_rev': '1'},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'preview_mode': 'none', 'include_compare': True},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'preview_mode': 'none', 'preview_region': [1, 1, 4, 4]},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'preview_region': [7, 7, 4, 4]},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'preview_region': [1, 1, 4]},
            {'canvas': str(canvas), 'strokes': ['px 1 1 1'], 'dry_run': 'yes'},
            {'canvas': str(canvas), 'ops': [{'op': 'px', 'layer': 'bg', 'x': 1, 'y': 1, 'index': 1}, {'op': 'rect', 'layer': 'bg', 'x': 6, 'y': 6, 'w': 4, 'h': 4, 'index': 1}]},
        ]
        for args in bad_calls:
            with self.subTest(args=args):
                res = self.client.call('pixelpad_paint', args)
                self.assertTrue(res['isError'], f'Expected error; got {res}')
        self.assertEqual(canvas.read_bytes(), before, 'Rejected input must not modify the canvas')
        self.assertEqual(core.load_canvas(canvas)['state']['rev'], 0)

    def test_legacy_strokes_preview_region_none_expected_rev_and_export(self) -> None:
        canvas = self.create_canvas('flat.json', size='16x16')
        res = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'strokes': ['rect 2 2 3 3 1', 'px 4 4 2'],
        })
        self.assertFalse(res['isError'], _texts(res))
        self.assertIn('Committed r1', _texts(res))
        self.assertEqual(len(_images(res)), 1, 'Default batch returns at most one image')
        im = self.decode_image(res)
        self.assertEqual(im.size, (256, 256))
        self.assertEqual(self.pixel(im, 2, 2, 16), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(self.pixel(im, 4, 4, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(core.load_canvas(canvas)['state']['rev'], 1)

        res_none = self.client.call('pixelpad_paint', {
            'canvas': str(canvas), 'strokes': ['px 1 1 2'], 'preview_mode': 'none', 'expected_rev': 1,
        })
        self.assertFalse(res_none['isError'], _texts(res_none))
        self.assertEqual(len(_images(res_none)), 0, 'preview_mode="none" disables image return')
        self.assertIn('Committed r2', _texts(res_none))

        stale_before = canvas.read_bytes()
        stale = self.client.call('pixelpad_paint', {
            'canvas': str(canvas), 'strokes': ['px 1 2 2'], 'expected_rev': 1,
        })
        self.assertTrue(stale['isError'])
        self.assertIn('expected_rev', _texts(stale))
        self.assertEqual(canvas.read_bytes(), stale_before)

        res_region = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'strokes': ['px 2 2 2'],
            'expected_rev': 2,
            'preview_mode': 'clean',
            'preview_region': [1, 1, 4, 4],
        })
        self.assertFalse(res_region['isError'], _texts(res_region))
        self.assertEqual(len(_images(res_region)), 1)
        region_im = self.decode_image(res_region)
        self.assertEqual(region_im.size, (64, 64))
        self.assertEqual(self.pixel(region_im, 2, 2, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(region_im, 1, 1, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(region_im, 3, 3, 16), (0xE0, 0x30, 0x30, 255))

        opened = self.client.call('pixelpad_open', {
            'action': 'open', 'canvas': str(canvas), 'preview_mode': 'none',
        })
        self.assertFalse(opened['isError'], _texts(opened))
        self.assertEqual(len(_images(opened)), 0)

        exported = self.client.call('pixelpad_export', {'canvas': str(canvas), 'scale': 4})
        self.assertFalse(exported['isError'], _texts(exported))
        native = canvas.with_suffix('.png')
        scaled = canvas.with_name('flat-4x.png')
        self.assertTrue(native.is_file())
        self.assertTrue(scaled.is_file())
        with Image.open(native) as im_native:
            self.assertEqual(im_native.size, (16, 16))
            rgba = im_native.convert('RGBA')
            self.assertEqual(rgba.getpixel((0, 0)), (0x30, 0xB0, 0x50, 255))
            self.assertEqual(rgba.getpixel((1, 1)), (0x30, 0xB0, 0x50, 255))
            self.assertEqual(rgba.getpixel((2, 1)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((3, 3)), (0x30, 0xB0, 0x50, 255))
            self.assertEqual(rgba.getpixel((2, 2)), (0xE0, 0x30, 0x30, 255))
        with Image.open(scaled) as im_scaled:
            self.assertEqual(im_scaled.size, (64, 64))
            rgba = im_scaled.convert('RGBA')
            self.assertEqual(rgba.getpixel((1 * 4 + 2, 1 * 4 + 2)), (0x30, 0xB0, 0x50, 255))
            self.assertEqual(rgba.getpixel((2 * 4 + 2, 1 * 4 + 2)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((3 * 4 + 2, 3 * 4 + 2)), (0x30, 0xB0, 0x50, 255))

        viewed = self.client.call('pixelpad_view', {
            'canvas': str(canvas), 'mode': 'clean', 'region': [1, 1, 4, 4],
        })
        self.assertFalse(viewed['isError'], _texts(viewed))
        view_im = self.decode_image(viewed)
        self.assertEqual(view_im.size, (64, 64))

        undone = self.client.call('pixelpad_undo', {'canvas': str(canvas), 'steps': 1})
        self.assertFalse(undone['isError'], _texts(undone))
        self.assertEqual(len(_images(undone)), 1)

    def test_work_root_confinement(self) -> None:
        outside_canvas = self.outside / 'outside.json'
        res = self.client.call('pixelpad_open', {
            'action': 'create', 'canvas': str(outside_canvas), 'size': '8x8', 'palette': '1=#E03030',
        })
        self.assertTrue(res['isError'])
        self.assertIn('work root', _texts(res))
        self.assertFalse(outside_canvas.exists())

        escape_name = f'escape_{self.work.name}.json'
        escaped = self.client.call('pixelpad_open', {
            'action': 'create', 'canvas': f'../{escape_name}', 'size': '8x8',
        })
        self.assertTrue(escaped['isError'])
        self.assertIn('work root', _texts(escaped))
        self.assertFalse((self.work.parent / escape_name).exists())

        rel = self.client.call('pixelpad_open', {
            'action': 'create', 'canvas': 'nested/rel.json', 'size': '8x8', 'palette': '1=#E03030',
        })
        self.assertFalse(rel['isError'], _texts(rel))
        self.assertTrue((self.work / 'nested' / 'rel.json').is_file())

        branch = self.client.call('pixelpad_open', {
            'action': 'branch', 'canvas': str(self.work / 'nested' / 'rel.json'), 'destination': str(self.outside / 'branch.json'),
        })
        self.assertTrue(branch['isError'])
        self.assertIn('work root', _texts(branch))
        self.assertFalse((self.outside / 'branch.json').exists())

        shutil.copyfile(self.work / 'nested' / 'rel.json', self.outside / 'copied.json')
        for name, args in [
            ('pixelpad_inspect', {'canvas': str(self.work / 'nested' / 'rel.json'), 'mode': 'diff', 'against': str(self.outside / 'copied.json')}),
            ('pixelpad_view', {'canvas': str(self.work / 'nested' / 'rel.json'), 'mode': 'compare', 'against': str(self.outside / 'copied.json')}),
        ]:
            with self.subTest(name=name):
                call = self.client.call(name, args)
                self.assertTrue(call['isError'])
                self.assertIn('work root', _texts(call))

        subroot = self.work / 'subroot'
        subroot.mkdir()
        sub_client = self._start_client(env_extra={'PIXELPAD_MCP_ROOT': str(subroot)})
        try:
            sub_client.initialize()
            ok = sub_client.call('pixelpad_open', {
                'action': 'create', 'canvas': 'a.json', 'size': '8x8', 'palette': '1=#E03030',
            })
            self.assertFalse(ok['isError'], _texts(ok))
            self.assertTrue((subroot / 'a.json').is_file())
            outside_sub = sub_client.call('pixelpad_open', {
                'action': 'create', 'canvas': str(self.work / 'root_level.json'), 'size': '8x8',
            })
            self.assertTrue(outside_sub['isError'])
            self.assertIn('work root', _texts(outside_sub))
            self.assertFalse((self.work / 'root_level.json').exists())
        finally:
            sub_client.close()

    def test_fixed_cwd_two_project_roots_keep_same_relative_names_separate(self) -> None:
        fern_root = self.work / 'elf64-fern' / 'work'
        mist_root = self.work / 'elf64-mist' / 'work'
        fern_root.mkdir(parents=True)
        mist_root.mkdir(parents=True)
        shared_archive = self.work / 'archive'
        clients: list[McpClient] = []
        try:
            for root, palette in ((fern_root, '1=#E03030'), (mist_root, '1=#30B050')):
                client = McpClient(self.mcp_script, self.work, env_extra={
                    'PIXELPAD_MCP_ROOT': str(root),
                    'PIXELPAD_ARCHIVE_DIR': str(shared_archive),
                })
                clients.append(client)
                client.initialize()
                opened = client.call('pixelpad_open', {
                    'action': 'create', 'canvas': '01-base.json', 'size': '8x8', 'palette': palette,
                })
                self.assertFalse(opened['isError'], _texts(opened))
                painted = client.call('pixelpad_paint', {
                    'canvas': '01-base.json', 'strokes': ['rect 1 1 2 2 1'], 'preview_mode': 'none',
                })
                self.assertFalse(painted['isError'], _texts(painted))
                exported = client.call('pixelpad_export', {'canvas': '01-base.json', 'scale': 4})
                self.assertFalse(exported['isError'], _texts(exported))

            fern = fern_root / '01-base.json'
            mist = mist_root / '01-base.json'
            self.assertTrue(fern.is_file() and mist.is_file())
            self.assertNotEqual(fern.read_bytes(), mist.read_bytes())
            for base in (fern, mist):
                with Image.open(base.with_suffix('.png')) as image:
                    self.assertEqual(image.size, (8, 8))
                self.assertTrue(base.with_name('01-base-4x.png').is_file())
                work_state = base.parent / '_pixelpad' / '01-base'
                self.assertTrue((work_state / 'history.json').is_file())
                self.assertTrue((work_state / 'latest-native.png').is_file())
                self.assertFalse((self.work / '01-base.json').exists())
                self.assertFalse((self.work / '_pixelpad').exists())
            with Image.open(fern.with_suffix('.png')) as fern_img, Image.open(mist.with_suffix('.png')) as mist_img:
                self.assertEqual(fern_img.convert('RGBA').getpixel((0, 0)), (0xE0, 0x30, 0x30, 255))
                self.assertEqual(mist_img.convert('RGBA').getpixel((0, 0)), (0x30, 0xB0, 0x50, 255))
            snapshots = sorted(shared_archive.rglob('snapshot.json'))
            self.assertEqual(len(snapshots), 2)
            self.assertEqual(len({path.parent.parent for path in snapshots}), 2,
                             'Shared archive env must key records by resolved canvas path')
            cross = clients[0].call('pixelpad_open', {'action': 'open', 'canvas': str(mist)})
            self.assertTrue(cross['isError'])
            self.assertIn('work root', _texts(cross))
        finally:
            for client in clients:
                client.close()


@unittest.skipUnless(LAYER_READY, LAYER_SKIP)
class TestMcpStdioLayerOps(McpStdioTestBase):
    def test_single_batch_two_layers_move_reveal_restart_and_export(self) -> None:
        canvas = self.create_canvas('layers.json', size='16x16')
        batch_one = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'expected_rev': 0,
            'preview_mode': 'clean',
            'ops': [
                {'op': 'colors', 'values': {'3': '#3040E0'}},
                {'layer': 'bg', 'ops': [
                    {'op': 'rect', 'x': 2, 'y': 2, 'w': 6, 'h': 6, 'index': 1},
                    {'op': 'row', 'x': 2, 'y': 8, 'runs': [{'index': 1, 'count': 2}]},
                ]},
                {'layer': 'fg', 'ops': [
                    {'op': 'obj', 'id': 'hero', 'name': 'Hero', 'role': 'hero'},
                    {'op': 'rect', 'x': 4, 'y': 4, 'w': 4, 'h': 4, 'index': 2},
                    {'op': 'px', 'x': 4, 'y': 4, 'index': 3},
                ]},
            ],
        })
        self.assertFalse(batch_one['isError'], _texts(batch_one))
        self.assertIn('Committed r1', _texts(batch_one))
        self.assertIn('layers=base, bg, fg', _texts(batch_one))
        self.assertEqual(len(_images(batch_one)), 1)
        im = self.decode_image(batch_one)
        self.assertEqual(im.size, (256, 256))
        self.assertEqual(self.pixel(im, 2, 2, 16), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(self.pixel(im, 4, 4, 16), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(self.pixel(im, 5, 5, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im, 1, 1, 16)[3], 0)

        history = self.client.call('pixelpad_inspect', {'canvas': str(canvas), 'mode': 'history'})
        self.assertEqual(_texts(history).count('prev_rev=r0'), 1, 'One batch must be one history node')
        layers = self.client.call('pixelpad_inspect', {'canvas': str(canvas), 'mode': 'layers'})
        self.assertEqual(_texts(layers), 'r1 | layers(bottom->top): base, bg, fg')

        batch_two = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'expected_rev': 1,
            'preview_mode': 'clean',
            'ops': [
                {'op': 'layer_move', 'layer': 'fg', 'dx': 3, 'dy': 2},
                {'op': 'layer_move', 'id': 'bg', 'dx': 1, 'dy': 0},
                {'op': 'layer_order', 'id': 'fg', 'index': 0},
            ],
        })
        self.assertFalse(batch_two['isError'], _texts(batch_two))
        self.assertIn('Committed r2', _texts(batch_two))
        self.assertIn('layers=fg, base, bg', _texts(batch_two))
        self.assertEqual(len(_images(batch_two)), 1)
        im2 = self.decode_image(batch_two)
        self.assertEqual(im2.size, (256, 256))
        self.assertEqual(self.pixel(im2, 4, 4, 16), (0xE0, 0x30, 0x30, 255), 'Moved foreground reveals background')
        self.assertEqual(self.pixel(im2, 7, 6, 16), (0xE0, 0x30, 0x30, 255), 'Background now above foreground at overlap')
        self.assertEqual(self.pixel(im2, 8, 6, 16), (0xE0, 0x30, 0x30, 255), 'Layer order controls occlusion')
        self.assertEqual(self.pixel(im2, 10, 6, 16), (0x30, 0xB0, 0x50, 255), 'Foreground visible outside background')
        self.assertEqual(self.pixel(im2, 11, 6, 16)[3], 0)

        layers2 = self.client.call('pixelpad_inspect', {'canvas': str(canvas), 'mode': 'layers'})
        self.assertEqual(_texts(layers2), 'r2 | layers(bottom->top): fg, base, bg')

        # Restart: close and reopen a fresh server process.
        self.client.close()
        self.client = self._start_client()
        self.client.initialize()
        reopened = self.client.call('pixelpad_open', {'action': 'open', 'canvas': str(canvas)})
        self.assertFalse(reopened['isError'], _texts(reopened))
        self.assertIn('Layers(bottom->top): fg, base, bg', _texts(reopened))
        self.assertEqual(len(_images(reopened)), 1)

        layers3 = self.client.call('pixelpad_inspect', {'canvas': str(canvas), 'mode': 'layers'})
        self.assertEqual(_texts(layers3), 'r2 | layers(bottom->top): fg, base, bg')

        stale = self.client.call('pixelpad_paint', {
            'canvas': str(canvas), 'expected_rev': 1,
            'ops': [{'layer': 'fg', 'ops': [{'op': 'px', 'x': 2, 'y': 1, 'index': 3}]}],
        })
        self.assertTrue(stale['isError'])
        self.assertIn('expected_rev', _texts(stale))

        after_restart = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'expected_rev': 2,
            'preview_mode': 'clean',
            'preview_region': [1, 1, 4, 4],
            'ops': [{'layer': 'fg', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 3}]}],
        })
        self.assertFalse(after_restart['isError'], _texts(after_restart))
        self.assertIn('Committed r3', _texts(after_restart))
        self.assertEqual(len(_images(after_restart)), 1)
        region = self.decode_image(after_restart)
        self.assertEqual(region.size, (64, 64))
        self.assertEqual(self.pixel(region, 1, 1, 16), (0x30, 0x40, 0xE0, 255))

        no_image = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'preview_mode': 'none',
            'ops': [{'layer': 'fg', 'ops': [{'op': 'px', 'x': 2, 'y': 1, 'index': 3}]}],
        })
        self.assertFalse(no_image['isError'], _texts(no_image))
        self.assertEqual(len(_images(no_image)), 0)
        self.assertIn('Committed r4', _texts(no_image))

        view = self.client.call('pixelpad_view', {'canvas': str(canvas), 'mode': 'native'})
        self.assertFalse(view['isError'], _texts(view))
        native_view = self.decode_image(view)
        self.assertEqual(native_view.size, (16, 16))
        self.assertEqual(native_view.getpixel((3, 3)), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(native_view.getpixel((6, 5)), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(native_view.getpixel((9, 5)), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(native_view.getpixel((0, 0)), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(native_view.getpixel((1, 0)), (0x30, 0x40, 0xE0, 255))

        exported = self.client.call('pixelpad_export', {'canvas': str(canvas), 'scale': 4})
        self.assertFalse(exported['isError'], _texts(exported))
        native_png = canvas.with_suffix('.png')
        scaled_png = canvas.with_name('layers-4x.png')
        self.assertTrue(native_png.is_file())
        self.assertTrue(scaled_png.is_file())
        with Image.open(native_png) as im_native:
            self.assertEqual(im_native.size, (16, 16))
            rgba = im_native.convert('RGBA')
            self.assertEqual(rgba.getpixel((3, 3)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((6, 5)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((9, 5)), (0x30, 0xB0, 0x50, 255))
            self.assertEqual(rgba.getpixel((0, 0)), (0x30, 0x40, 0xE0, 255))
            self.assertEqual(rgba.getpixel((2, 7)), (0xE0, 0x30, 0x30, 255))
        with Image.open(scaled_png) as im_scaled:
            self.assertEqual(im_scaled.size, (64, 64))
            rgba = im_scaled.convert('RGBA')
            self.assertEqual(rgba.getpixel((3 * 4 + 2, 3 * 4 + 2)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((7 * 4 + 2, 5 * 4 + 2)), (0xE0, 0x30, 0x30, 255))
            self.assertEqual(rgba.getpixel((9 * 4 + 2, 5 * 4 + 2)), (0x30, 0xB0, 0x50, 255))

    def test_visibility_lock_and_atomic_error_rollback(self) -> None:
        canvas = self.create_canvas('lock.json', size='8x8', palette='1=#E03030;2=#30B050')
        setup = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [
                {'layer': 'bg', 'ops': [{'op': 'rect', 'x': 1, 'y': 1, 'w': 4, 'h': 4, 'index': 1}]},
                {'layer': 'fg', 'ops': [{'op': 'rect', 'x': 2, 'y': 2, 'w': 2, 'h': 2, 'index': 2}]},
            ],
        })
        self.assertFalse(setup['isError'], _texts(setup))
        self.assertIn('Committed r1', _texts(setup))
        im = self.decode_image(setup)
        self.assertEqual(self.pixel(im, 2, 2, 16), (0x30, 0xB0, 0x50, 255))

        hidden = self.client.call('pixelpad_paint', {
            'canvas': str(canvas), 'expected_rev': 1,
            'ops': [{'op': 'layer_hide', 'layer': 'fg'}],
        })
        self.assertFalse(hidden['isError'], _texts(hidden))
        self.assertIn('fg(hidden)', _texts(hidden))
        im_hidden = self.decode_image(hidden)
        self.assertEqual(self.pixel(im_hidden, 2, 2, 16), (0xE0, 0x30, 0x30, 255), 'Hidden layer is not composited')
        self.assertEqual(self.pixel(im_hidden, 1, 1, 16), (0xE0, 0x30, 0x30, 255))

        shown = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [{'op': 'layer_show', 'id': 'fg'}, {'op': 'layer_lock', 'id': 'fg'}],
        })
        self.assertFalse(shown['isError'], _texts(shown))
        self.assertIn('Committed r3', _texts(shown))
        self.assertIn('fg(locked)', _texts(shown))

        before = canvas.read_bytes()
        locked_paint = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [{'layer': 'fg', 'ops': [{'op': 'px', 'x': 1, 'y': 6, 'index': 2}]}],
        })
        self.assertTrue(locked_paint['isError'])
        self.assertEqual(canvas.read_bytes(), before, 'Locked layer edit must roll back atomically')

        locked_move = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [{'op': 'layer_move', 'layer': 'fg', 'dx': 1, 'dy': 0}],
        })
        self.assertTrue(locked_move['isError'])
        self.assertEqual(canvas.read_bytes(), before)

        mid_batch = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [
                {'layer': 'bg', 'ops': [{'op': 'px', 'x': 5, 'y': 5, 'index': 1}]},
                {'layer': 'fg', 'ops': [{'op': 'px', 'x': 1, 'y': 7, 'index': 2}]},
            ],
        })
        self.assertTrue(mid_batch['isError'], 'Error late in a batch must reject the whole batch')
        self.assertEqual(canvas.read_bytes(), before, 'Earlier ops in a failing batch must not persist')
        view = self.client.call('pixelpad_view', {'canvas': str(canvas), 'mode': 'native'})
        native_view = self.decode_image(view)
        self.assertEqual(native_view.getpixel((4, 4))[3], 0, 'Pixel from rolled-back batch stays transparent')
        self.assertEqual(native_view.getpixel((0, 0)), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(native_view.getpixel((1, 1)), (0x30, 0xB0, 0x50, 255))

        invalid_batch = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [
                {'op': 'px', 'layer': 'bg', 'x': 7, 'y': 7, 'index': 1},
                {'op': 'rect', 'layer': 'bg', 'x': 7, 'y': 7, 'w': 4, 'h': 4, 'index': 1},
            ],
        })
        self.assertTrue(invalid_batch['isError'])
        self.assertEqual(canvas.read_bytes(), before)

        unlocked = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [
                {'op': 'layer_unlock', 'id': 'fg'},
                {'layer': 'fg', 'ops': [{'op': 'px', 'x': 1, 'y': 6, 'index': 2}]},
                {'op': 'layer_move', 'layer': 'fg', 'dx': 1, 'dy': 0},
            ],
        })
        self.assertFalse(unlocked['isError'], _texts(unlocked))
        self.assertNotIn('locked', _texts(unlocked).split('layers=')[-1])
        view2 = self.client.call('pixelpad_view', {'canvas': str(canvas), 'mode': 'native'})
        native2 = self.decode_image(view2)
        self.assertEqual(native2.getpixel((1, 5)), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(native2.getpixel((2, 1)), (0x30, 0xB0, 0x50, 255))

    def test_colors_selectors_objects_in_structured_batch(self) -> None:
        canvas = self.create_canvas('objects.json', size='8x8', palette='1=#E03030')
        first = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [
                {'op': 'colors', 'values': {'2': '#30B050', '3': '#3040E0'}},
                {'layer': 'art', 'ops': [
                    {'op': 'obj', 'id': 'box', 'name': 'Box'},
                    {'op': 'rect', 'x': 1, 'y': 1, 'w': 3, 'h': 3, 'index': 1},
                    {'op': 'row', 'x': 1, 'y': 5, 'runs': [{'index': 2, 'count': 2}, {'index': 3, 'count': 2}]},
                    {'op': 'col', 'x': 6, 'y': 1, 'indices': [3, 2]},
                ]},
            ],
        })
        self.assertFalse(first['isError'], _texts(first))
        self.assertEqual(len(_images(first)), 1)
        im = self.decode_image(first)
        self.assertEqual(self.pixel(im, 2, 2, 16), (0xE0, 0x30, 0x30, 255))
        self.assertEqual(self.pixel(im, 1, 5, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im, 3, 5, 16), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(self.pixel(im, 6, 1, 16), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(self.pixel(im, 6, 2, 16), (0x30, 0xB0, 0x50, 255))
        self.assertIn('layers=base, art', _texts(first))

        second = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'preview_mode': 'clean',
            'ops': [
                {'op': 'fill', 'layer': 'art', 'selector': {'cells': [1, 2, 9]}, 'index': 3},
                {'op': 'erase', 'layer': 'art', 'selector': {'rect': [2, 1, 1, 1]}},
                {'op': 'replace', 'layer': 'art', 'selector': {'all': True}, 'from': 1, 'to': 2},
                {'op': 'assign', 'layer': 'art', 'selector': {'all': True}, 'id': 'box'},
                {'op': 'obj_none', 'layer': 'art'},
            ],
        })
        self.assertFalse(second['isError'], _texts(second))
        self.assertEqual(len(_images(second)), 1)
        im2 = self.decode_image(second)
        self.assertEqual(self.pixel(im2, 1, 1, 16), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(self.pixel(im2, 2, 1, 16)[3], 0)
        self.assertEqual(self.pixel(im2, 3, 1, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im2, 2, 2, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im2, 1, 2, 16), (0x30, 0x40, 0xE0, 255))
        self.assertEqual(self.pixel(im2, 1, 3, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im2, 3, 3, 16), (0x30, 0xB0, 0x50, 255))
        self.assertEqual(self.pixel(im2, 1, 5, 16), (0x30, 0xB0, 0x50, 255))

        obj_info = self.client.call('pixelpad_inspect', {'canvas': str(canvas), 'mode': 'obj', 'obj': 'box'})
        self.assertFalse(obj_info['isError'], _texts(obj_info))
        stats = json.loads(_texts(obj_info))
        self.assertEqual(stats['pixel_count'], 14)
        self.assertEqual(stats['name'], 'Box')

    def test_archive_env_is_handled_by_core_across_restart(self) -> None:
        archive = self.work / 'archive_records'
        self.client.close()
        self.client = self._start_client(env_extra={'PIXELPAD_ARCHIVE_DIR': str(archive)})
        self.client.initialize()
        canvas = self.create_canvas('archive.json', size='8x8', palette='1=#E03030;2=#30B050')
        first = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [{'layer': 'a', 'ops': [{'op': 'px', 'x': 1, 'y': 1, 'index': 1}]}],
        })
        self.assertFalse(first['isError'], _texts(first))
        records = sorted(archive.rglob('snapshot.json'))
        self.assertEqual(len(records), 1, f'Expected one archive record under {archive}')

        self.client.close()
        self.client = self._start_client(env_extra={'PIXELPAD_ARCHIVE_DIR': str(archive)})
        self.client.initialize()
        second = self.client.call('pixelpad_paint', {
            'canvas': str(canvas),
            'ops': [{'layer': 'a', 'ops': [{'op': 'px', 'x': 2, 'y': 1, 'index': 2}]}],
        })
        self.assertFalse(second['isError'], _texts(second))
        records = sorted(archive.rglob('snapshot.json'))
        self.assertEqual(len(records), 2, 'Archive must gain one immutable record per commit across restarts')
        payload = json.loads(records[0].read_text(encoding='utf-8'))
        self.assertEqual(payload['format'], 'pixelpad/3')
        self.assertEqual([layer['id'] for layer in payload['layers']][-1], 'a')


if __name__ == '__main__':
    unittest.main(verbosity=2)
