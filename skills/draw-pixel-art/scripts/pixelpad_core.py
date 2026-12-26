"""Core canvas model, edit transactions, versioning, and rendering for PixelPad.

All coordinates and cell IDs are 1-based (origin at top-left, row-major).
Palette index 0 is always transparent; indices 1..255 hold opaque #RRGGBB colors.
Pillow is imported lazily inside rendering helpers so pure-JSON workflows work
without Pillow installed.
"""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any


FORMAT = 'pixel-painter/1'
HISTORY = 20
MAX_SIDE = 128
MAX_RENDER_SIDE = 4096
LARGE_NUMBERED_CELL_LIMIT = 1024  # > 32x32 requires --region or explicit --full

CHECKER_LIGHT = (244, 244, 244)
CHECKER_DARK = (224, 224, 224)
BG_PAIR_LIGHT = (255, 255, 255)
BG_PAIR_DARK = (35, 39, 50)

STROKES = {
    'fill': 'IDS INDEX  (e.g. "1~3,9,12~17" 2)',
    'px': 'X Y INDEX',
    'row': 'Y X INDEX...  (e.g. 3 2 1 2*5 1)',
    'col': 'X Y INDEX...',
    'rect': 'X Y WIDTH HEIGHT INDEX',
    'colors': '"1=#B53542;2=#FBB244"  (replace or append palette entries)',
}


def check(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def normalize_color(value: Any) -> str:
    check(
        isinstance(value, str) and re.fullmatch(r'#[0-9A-Fa-f]{6}', value),
        f'Expected #RRGGBB, got {value!r}',
    )
    return value.upper()


def parse_rgb(hex_color: str) -> tuple[int, int, int]:
    norm = normalize_color(hex_color)
    return tuple(bytes.fromhex(norm[1:]))  # type: ignore[return-value]


def set_colors(palette: list[dict[str, Any]], spec: str) -> None:
    cleaned = spec.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    check(bool(cleaned), 'Empty palette specification')
    seen: set[int] = set()
    for entry in cleaned.split(';'):
        if not entry.strip():
            continue
        key, separator, value = entry.strip().partition('=')
        check(separator and key.isdecimal(), f'Invalid palette assignment: {entry!r}')
        index = int(key)
        check(index not in seen, f'Duplicate palette index {index}')
        seen.add(index)
        if index == 0:
            check(value.strip() == 'transparent', 'Index 0 must stay transparent')
            continue
        check(
            index <= len(palette) and index < 256,
            f'Palette entries must be consecutive (next: {len(palette)}, maximum: 255)',
        )
        item = {'i': index, 'v': normalize_color(value.strip())}
        if index == len(palette):
            palette.append(item)
        else:
            palette[index] = item


def validate_dimensions(width: Any, height: Any) -> None:
    check(
        type(width) is int and type(height) is int and 1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE,
        f'Width and height must each be 1..{MAX_SIDE}',
    )


def parse_size(size: str) -> tuple[int, int]:
    parts = size.lower().replace('×', 'x').split('x')
    check(len(parts) == 2 and all(p.strip().isdecimal() for p in parts),
          f'Invalid size {size!r}; expected WIDTHxHEIGHT (e.g. 16x16 or 32x24)')
    width, height = int(parts[0].strip()), int(parts[1].strip())
    validate_dimensions(width, height)
    return width, height


def new_canvas(size: str, spec: str | None = None) -> dict[str, Any]:
    width, height = parse_size(size)
    palette: list[dict[str, Any]] = [{'i': 0, 'v': 'transparent'}]
    if spec:
        set_colors(palette, spec)
    return {
        'format': FORMAT,
        'w': width,
        'h': height,
        'palette': palette,
        'grid': [[0] * width for _ in range(height)],
        'locked': False,
        'rev': 0,
        'undo': [],
    }


def validate_board(board: dict[str, Any]) -> None:
    check(isinstance(board, dict), 'Canvas JSON must be an object')
    width, height = board['w'], board['h']
    validate_dimensions(width, height)
    palette = board['palette']
    check(isinstance(palette, list) and 1 <= len(palette) <= 256, 'Invalid palette size')
    for index, entry in enumerate(palette):
        check(isinstance(entry, dict) and entry.get('i') == index,
              'Palette indices must start at 0 and be consecutive')
        if index == 0:
            check(entry.get('v') == 'transparent', 'Index 0 must be transparent')
        else:
            normalize_color(entry.get('v'))
    grid = board['grid']
    check(
        isinstance(grid, list) and len(grid) == height and all(isinstance(row, list) and len(row) == width for row in grid),
        'Grid size mismatch',
    )
    check(
        all(type(value) is int and 0 <= value < len(palette) for row in grid for value in row),
        'Unknown palette index in grid',
    )


def load_canvas(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    check(target.suffix.lower() == '.json', 'Input must be a pixelpad JSON canvas (.json)')
    board = json.loads(target.read_text(encoding='utf-8-sig'))
    validate_board(board)
    if 'locked' not in board:
        board['locked'] = False
    if 'undo' not in board:
        board['undo'] = []
    if 'rev' not in board:
        board['rev'] = 0
    return board


def save_canvas(path: Path | str, board: dict[str, Any], create: bool = False) -> None:
    target = Path(path)
    check(target.suffix.lower() == '.json', 'Canvas filename must end in .json')
    validate_board(board)
    board['name'] = target.stem
    data = json.dumps(board, ensure_ascii=False, separators=(',', ':')) + '\n'
    target.parent.mkdir(parents=True, exist_ok=True)
    if create:
        with target.open('x', encoding='utf-8') as stream:
            stream.write(data)
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(data, encoding='utf-8')
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def clone_board(board: dict[str, Any], lock_shape: bool = False) -> dict[str, Any]:
    return {
        'format': FORMAT,
        'w': board['w'],
        'h': board['h'],
        'palette': [dict(entry) for entry in board['palette']],
        'grid': [row.copy() for row in board['grid']],
        'locked': bool(lock_shape),
        'rev': 0,
        'undo': [],
    }


def select_ids(spec: str, limit: int) -> list[int]:
    selected: set[int] = set()
    cleaned = spec.replace('，', ',').replace('～', '~').strip()
    check(bool(cleaned), 'Empty cell selection')
    for group in cleaned.split(','):
        token = group.strip()
        match = re.fullmatch(r'(\d+)(?:~(\d+))?', token)
        check(match, f'Invalid cell selection: {group!r}. Use 1,3 or 1~3')
        start = int(match[1])
        end = int(match[2] or match[1])
        check(1 <= start <= end <= limit, f'Invalid range {group!r}, expected 1..{limit}')
        selected.update(range(start, end + 1))
    return sorted(selected)


def check_bounds(board: dict[str, Any], left: int, top: int, width: int, height: int) -> None:
    check(
        width > 0 and height > 0 and 1 <= left <= board['w'] - width + 1
        and 1 <= top <= board['h'] - height + 1,
        f"Area ({left},{top}) {width}x{height} is outside {board['w']}x{board['h']}",
    )


def parse_stroke_line(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith('#'):
        return []
    try:
        tokens = shlex.split(stripped)
    except ValueError:
        tokens = stripped.split()
    return tokens


def apply_stroke(board: dict[str, Any], words: list[str]) -> None:
    grid = board['grid']
    width = board['w']

    def paint(column: int, row: int, index: int) -> None:
        check(0 <= index < len(board['palette']), f'Unknown palette index {index}')
        if board.get('locked') and bool(grid[row][column]) != bool(index):
            raise ValueError(f'Shape locked: cell {row * width + column + 1} cannot change opacity')
        grid[row][column] = index

    match words:
        case ['colors', *rest] if rest:
            set_colors(board['palette'], ' '.join(rest))
        case ['fill', spec, shade]:
            for cell in select_ids(spec, width * board['h']):
                row, column = divmod(cell - 1, width)
                paint(column, row, int(shade))
        case ['px', left, top, shade]:
            lx, ty = int(left), int(top)
            check_bounds(board, lx, ty, 1, 1)
            paint(lx - 1, ty - 1, int(shade))
        case ['rect', left, top, across, down, shade]:
            lx, ty, w, h = map(int, (left, top, across, down))
            check_bounds(board, lx, ty, w, h)
            idx = int(shade)
            for row in range(ty - 1, ty - 1 + h):
                for column in range(lx - 1, lx - 1 + w):
                    paint(column, row, idx)
        case ['row' | 'col' as direction, first, second, *tokens] if tokens:
            horizontal = direction == 'row'
            lx, ty = (int(second), int(first)) if horizontal else (int(first), int(second))
            indices: list[int] = []
            for token in tokens:
                run = re.fullmatch(r'(\d+)(?:\*(\d+))?', token)
                check(run, f'Invalid colour run: {token!r}. Use INDEX or INDEX*COUNT')
                count = int(run[2] or 1)
                check(1 <= count <= MAX_SIDE - len(indices), 'Empty or oversized row/column')
                indices.extend([int(run[1])] * count)
            check_bounds(board, lx, ty, len(indices) if horizontal else 1, 1 if horizontal else len(indices))
            for offset, index in enumerate(indices):
                paint(lx - 1 + (offset if horizontal else 0), ty - 1 + (0 if horizontal else offset), index)
        case _:
            raise ValueError('Expected a stroke: fill, px, row, col, rect or colors')


def compute_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    check(
        before['w'] == after['w'] and before['h'] == after['h'],
        f"Canvas sizes differ: {before['w']}x{before['h']} vs {after['w']}x{after['h']}",
    )
    w, h = after['w'], after['h']
    b_pal = {entry['i']: entry['v'] for entry in before['palette']}
    a_pal = {entry['i']: entry['v'] for entry in after['palette']}

    index_changed = 0
    shape_changed = 0
    visual_cells: list[tuple[int, int]] = []
    visual_ids: list[int] = []

    for y0 in range(h):
        b_row = before['grid'][y0]
        a_row = after['grid'][y0]
        for x0 in range(w):
            bi, ai = b_row[x0], a_row[x0]
            if bi != ai:
                index_changed += 1
            if bool(bi) != bool(ai):
                shape_changed += 1
            if b_pal.get(bi) != a_pal.get(ai):
                visual_cells.append((x0 + 1, y0 + 1))
                visual_ids.append(y0 * w + x0 + 1)

    bbox: tuple[int, int, int, int] | None = None
    if visual_cells:
        xs = [c[0] for c in visual_cells]
        ys = [c[1] for c in visual_cells]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        bbox = (min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)

    palette_changed = before['palette'] != after['palette']
    return {
        'index_changed': index_changed,
        'visual_changed': len(visual_cells),
        'shape_changed': shape_changed,
        'palette_changed': palette_changed,
        'bbox': bbox,
        'changed_ids': visual_ids,
    }


def reconstruct_previous_board(board: dict[str, Any], steps: int = 1) -> dict[str, Any]:
    undo_stack = board.get('undo', [])
    check(1 <= steps <= len(undo_stack), f'Available undo steps: {len(undo_stack)}')
    rebuilt = {
        'format': board.get('format', FORMAT),
        'w': board['w'],
        'h': board['h'],
        'palette': [dict(entry) for entry in board['palette']],
        'grid': [row.copy() for row in board['grid']],
        'locked': board.get('locked', False),
        'rev': board.get('rev', 0),
        'undo': undo_stack[:-steps],
    }
    for entry in reversed(undo_stack[-steps:]):
        rebuilt['palette'] = [dict(item) for item in entry['palette']]
        for number, row in entry['rows']:
            rebuilt['grid'][number] = row.copy()
    return rebuilt


def commit_strokes(
    canvas_path: Path | str,
    strokes: list[list[str]],
    *,
    dry_run: bool = False,
    auto_preview: bool = True,
    summary: str = '',
) -> dict[str, Any]:
    path = Path(canvas_path)
    board = load_canvas(path)
    check(board.get('format') == FORMAT, 'Use fork to make an editable copy of this legacy canvas')

    working = {
        'format': board['format'],
        'w': board['w'],
        'h': board['h'],
        'palette': [dict(entry) for entry in board['palette']],
        'grid': [row.copy() for row in board['grid']],
        'locked': board.get('locked', False),
        'rev': board.get('rev', 0),
        'undo': list(board.get('undo', [])),
    }

    for line_no, tokens in enumerate(strokes, 1):
        if not tokens:
            continue
        try:
            apply_stroke(working, tokens)
        except ValueError as error:
            raise ValueError(f'Line {line_no}: {error}') from error

    diff = compute_diff(board, working)
    changed_rows = [
        (number, board['grid'][number].copy())
        for number in range(board['h'])
        if board['grid'][number] != working['grid'][number]
    ]
    has_change = bool(changed_rows) or diff['palette_changed']

    result: dict[str, Any] = {
        'canvas': str(path),
        'w': working['w'],
        'h': working['h'],
        'locked': working['locked'],
        'dry_run': dry_run,
        'committed': False,
        'rev': board.get('rev', 0),
        'undo_depth': len(board.get('undo', [])),
        'index_changed': diff['index_changed'],
        'visual_changed': diff['visual_changed'],
        'shape_changed': diff['shape_changed'],
        'palette_changed': diff['palette_changed'],
        'bbox': diff['bbox'],
        'previews': {},
        'preview_error': None,
    }

    if dry_run or not has_change:
        return result

    undo_entry = {
        'rows': changed_rows,
        'palette': [dict(entry) for entry in board['palette']],
        'prev_rev': board.get('rev', 0),
        'visual_changed': diff['visual_changed'],
        'summary': summary or (strokes[0][0] if strokes else 'edit'),
    }
    working['undo'].append(undo_entry)
    working['undo'] = working['undo'][-HISTORY:]
    working['rev'] = int(board.get('rev', 0)) + 1
    save_canvas(path, working)

    result['committed'] = True
    result['rev'] = working['rev']
    result['undo_depth'] = len(working['undo'])

    preview_info = refresh_work_previews(
        path,
        working,
        previous_board=board,
        diff=diff,
        enabled=auto_preview,
    )
    result['previews'] = preview_info['files']
    result['preview_error'] = preview_info['error']
    return result


def undo_canvas(
    canvas_path: Path | str,
    steps: int = 1,
    *,
    auto_preview: bool = True,
) -> dict[str, Any]:
    path = Path(canvas_path)
    board = load_canvas(path)
    check(board.get('format') == FORMAT, 'Use fork to make an editable copy of this legacy canvas')
    check(1 <= steps <= len(board['undo']), f"Available undo steps: {len(board['undo'])}")

    before = {
        'format': board['format'],
        'w': board['w'],
        'h': board['h'],
        'palette': [dict(entry) for entry in board['palette']],
        'grid': [row.copy() for row in board['grid']],
        'locked': board.get('locked', False),
        'rev': board.get('rev', 0),
        'undo': list(board['undo']),
    }

    for _ in range(steps):
        prior = board['undo'].pop()
        board['palette'] = [dict(entry) for entry in prior['palette']]
        for number, row in prior['rows']:
            board['grid'][number] = row.copy()

    board['rev'] = int(board.get('rev', 0)) + 1
    save_canvas(path, board)
    diff = compute_diff(before, board)

    preview_info = refresh_work_previews(
        path,
        board,
        previous_board=before,
        diff=diff,
        enabled=auto_preview,
    )
    return {
        'canvas': str(path),
        'w': board['w'],
        'h': board['h'],
        'locked': board.get('locked', False),
        'steps_undone': steps,
        'rev': board['rev'],
        'undo_depth': len(board['undo']),
        'index_changed': diff['index_changed'],
        'visual_changed': diff['visual_changed'],
        'shape_changed': diff['shape_changed'],
        'palette_changed': diff['palette_changed'],
        'bbox': diff['bbox'],
        'previews': preview_info['files'],
        'preview_error': preview_info['error'],
    }


def canvas_info(board: dict[str, Any]) -> dict[str, Any]:
    width, height = board['w'], board['h']
    counts = Counter(value for row in board['grid'] for value in row)
    opaque = width * height - counts[0]
    palette_summary = [
        {'i': entry['i'], 'v': entry['v'], 'count': counts[entry['i']]}
        for entry in board['palette']
    ]
    return {
        'w': width,
        'h': height,
        'format': board.get('format', 'legacy'),
        'locked': bool(board.get('locked', False)),
        'rev': int(board.get('rev', 0)),
        'undo_depth': len(board.get('undo', [])),
        'opaque_cells': opaque,
        'total_cells': width * height,
        'used_colors': sum(1 for item in palette_summary if item['i'] > 0 and item['count'] > 0),
        'palette': palette_summary,
    }


def query_cells(board: dict[str, Any], spec: str) -> list[dict[str, Any]]:
    width, height = board['w'], board['h']
    grid = board['grid']
    rows = []
    for cell in select_ids(spec, width * height):
        y0, x0 = divmod(cell - 1, width)
        index = grid[y0][x0]
        rows.append({
            'id': cell,
            'x': x0 + 1,
            'y': y0 + 1,
            'index': index,
            'color': board['palette'][index]['v'],
        })
    return rows


def history_entries(board: dict[str, Any]) -> list[dict[str, Any]]:
    entries = []
    stack = board.get('undo', [])
    for offset, item in enumerate(reversed(stack), 1):
        entries.append({
            'steps_back': offset,
            'prev_rev': item.get('prev_rev'),
            'rows_saved': len(item.get('rows', [])),
            'visual_changed': item.get('visual_changed'),
            'summary': item.get('summary', 'edit'),
        })
    return entries


# ---------------------------------------------------------------------------
# Rendering helpers (Pillow imported lazily)
# ---------------------------------------------------------------------------

def smart_work_scale(width: int, height: int) -> int:
    side = max(width, height)
    if side <= 16:
        return 16
    if side <= 32:
        return 12
    if side <= 48:
        return 8
    if side <= 64:
        return 6
    return 4


def smart_export_scale(width: int, height: int) -> int:
    side = max(width, height)
    if side <= 32:
        return 16
    if side <= 64:
        return 8
    return 4


def ink_for(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    def linear(channel: int) -> float:
        value = channel / 255.0
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = map(linear, rgb)
    brightness = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return (255, 255, 255) if brightness < 0.179 else (0, 0, 0)


def _palette_rgba(board: dict[str, Any]) -> list[tuple[int, int, int, int]]:
    return [(0, 0, 0, 0)] + [(*parse_rgb(entry['v']), 255) for entry in board['palette'][1:]]


def _load_font(size: int):
    from PIL import ImageFont

    candidates = (
        'C:/Windows/Fonts/msyh.ttc',
        'C:/Windows/Fonts/msyhbd.ttc',
        'C:/Windows/Fonts/simhei.ttf',
        '/System/Library/Fonts/PingFang.ttc',
        '/System/Library/Fonts/STHeiti Medium.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    )
    for font_path in candidates:
        if os.path.exists(font_path):
            try:
                return ImageFont.truetype(font_path, size=size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _render_numbered_image(
    board: dict[str, Any],
    region: tuple[int, int, int, int],
    colors: list[tuple[int, int, int, int]],
    background: tuple[int, int, int] | None,
):
    from PIL import Image, ImageDraw, ImageFont

    left, top, width, height = region
    digits = len(str(board['w'] * board['h']))
    cell_size = 40 if digits <= 4 else 48
    font = ImageFont.load_default(size=16 if digits <= 3 else 13)
    image = Image.new('RGB', (width * cell_size, height * cell_size))
    draw = ImageDraw.Draw(image)
    for row in range(height):
        for column in range(width):
            source_row, source_column = top - 1 + row, left - 1 + column
            index = board['grid'][source_row][source_column]
            blank = CHECKER_LIGHT if (source_row + source_column) % 2 == 0 else CHECKER_DARK
            rgb = colors[index][:3] if index else (background or blank)
            ink = ink_for(rgb)
            line = tuple((7 * shade + mark) // 8 for shade, mark in zip(rgb, ink))
            start_x, start_y = column * cell_size, row * cell_size
            draw.rectangle((start_x, start_y, start_x + cell_size - 1, start_y + cell_size - 1), fill=rgb)
            draw.line(
                [(start_x, start_y + cell_size - 1), (start_x, start_y), (start_x + cell_size - 1, start_y)],
                fill=line,
            )
            label = str(source_row * board['w'] + source_column + 1)
            center = (start_x + cell_size // 2, start_y + cell_size // 2)
            draw.text(center, label, font=font, anchor='mm', fill=ink)
    return image


def _render_checker_image(
    board: dict[str, Any],
    region: tuple[int, int, int, int],
    colors: list[tuple[int, int, int, int]],
    scale: int,
    *,
    mode: str = 'checker',
):
    """Render with gray/white checkerboard ONLY on transparent (index 0) cells.

    Opaque subject pixels keep their exact, untouched palette RGB values.
    """
    from PIL import Image, ImageOps

    left, top, width, height = region
    rgb_pixels: list[tuple[int, int, int]] = []
    for r in range(height):
        src_r = top - 1 + r
        grid_row = board['grid'][src_r]
        for c in range(width):
            src_c = left - 1 + c
            idx = grid_row[src_c]
            if idx == 0:
                rgb_pixels.append(CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK)
            elif mode == 'silhouette':
                rgb_pixels.append((0, 0, 0))
            else:
                rgb_pixels.append(colors[idx][:3])

    image = Image.new('RGB', (width, height))
    image.putdata(rgb_pixels)
    if mode == 'gray':
        # Convert only opaque pixels to grayscale while keeping transparent checker neutral
        gray_img = ImageOps.grayscale(image).convert('RGB')
        gray_data = list(gray_img.getdata())
        merged = []
        pos = 0
        for r in range(height):
            src_r = top - 1 + r
            grid_row = board['grid'][src_r]
            for c in range(width):
                src_c = left - 1 + c
                if grid_row[src_c] == 0:
                    merged.append(CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK)
                else:
                    merged.append(gray_data[pos])
                pos += 1
        image.putdata(merged)
    if scale > 1:
        image = image.resize((width * scale, height * scale), Image.Resampling.NEAREST)
    return image


def _apply_grid_overlay(image, width: int, height: int, scale: int):
    from PIL import ImageDraw

    if scale < 4:
        return image
    out = image.convert('RGBA')
    overlay = out.copy()
    draw = ImageDraw.Draw(overlay)
    line_rgba = (128, 128, 128, 96)
    for c in range(1, width):
        x = c * scale
        draw.line([(x, 0), (x, height * scale - 1)], fill=line_rgba)
    for r in range(1, height):
        y = r * scale
        draw.line([(0, y), (width * scale - 1, y)], fill=line_rgba)
    from PIL import Image
    return Image.alpha_composite(out, overlay)


def render_image(
    board: dict[str, Any],
    *,
    background: str | None = None,
    scale: int = 1,
    mode: str = 'plain',
    region: tuple[int, int, int, int] | None = None,
    tile: int = 1,
    tile_seam: bool = False,
    allow_large_numbered: bool = False,
):
    from PIL import Image, ImageDraw, ImageOps

    region = region or (1, 1, board['w'], board['h'])
    check_bounds(board, *region)
    left, top, width, height = region
    check(1 <= tile <= 5, 'Tile repeat must be 1..5')

    colors = _palette_rgba(board)
    bg_rgb = parse_rgb(background) if background else None

    if mode == 'numbered':
        check(scale == 1, 'Numbered cells are enlarged automatically; omit --scale')
        check(tile == 1, '--tile cannot be combined with --numbered')
        if width * height > LARGE_NUMBERED_CELL_LIMIT and not allow_large_numbered:
            raise ValueError(
                f'Numbered region has {width * height} cells (>{LARGE_NUMBERED_CELL_LIMIT}). '
                'Pass --region X Y W H to inspect a focused area, or pass --full to force a full numbered map.'
            )
        return _render_numbered_image(board, region, colors, bg_rgb)

    if mode == 'bg-pair':
        check(tile == 1, '--tile cannot be combined with --bg-pair')
        eff_scale = scale if scale > 1 else smart_work_scale(width, height)
        check(1 <= eff_scale <= 64 and eff_scale * max(width, height) <= MAX_RENDER_SIDE,
              f'Invalid scale: 1..64, max {MAX_RENDER_SIDE} px per side')
        light = render_image(board, background='#FFFFFF', scale=eff_scale, mode='plain', region=region)
        dark = render_image(board, background='#232732', scale=eff_scale, mode='plain', region=region)
        pad = 12
        header = 24
        panel = Image.new('RGB', (light.width * 2 + pad * 3, light.height + header + pad * 2), (242, 244, 247))
        draw = ImageDraw.Draw(panel)
        from PIL import ImageFont
        font = _load_font(13)
        draw.text((pad, 6), 'Light (#FFFFFF)', fill=(30, 35, 42), font=font)
        draw.text((pad * 2 + light.width, 6), 'Dark (#232732)', fill=(30, 35, 42), font=font)
        panel.paste(light, (pad, header + pad // 2))
        panel.paste(dark, (pad * 2 + light.width, header + pad // 2))
        return panel

    check(
        1 <= scale <= 64 and scale * max(width, height) * tile <= MAX_RENDER_SIDE,
        f'Invalid scale/tile: max {MAX_RENDER_SIDE} px per side',
    )

    if mode == 'checker' or (bg_rgb is None and mode in ('checker-gray', 'checker-silhouette')):
        inner_mode = 'checker'
        if mode == 'checker-gray':
            inner_mode = 'gray'
        elif mode == 'checker-silhouette':
            inner_mode = 'silhouette'
        image = _render_checker_image(board, region, colors, scale, mode=inner_mode)
    else:
        image = Image.new('RGBA', (width, height))
        use_colors = [(0, 0, 0, rgba[3]) for rgba in colors] if mode == 'silhouette' else colors
        image.putdata([
            use_colors[index]
            for row in board['grid'][top - 1:top - 1 + height]
            for index in row[left - 1:left - 1 + width]
        ])
        if mode == 'gray':
            alpha = image.getchannel('A')
            image = ImageOps.grayscale(image).convert('RGBA')
            image.putalpha(alpha)
        if bg_rgb is not None:
            page = Image.new('RGB', image.size, bg_rgb)
            page.paste(image, mask=image.getchannel('A'))
            image = page
        if scale > 1:
            image = image.resize((width * scale, height * scale), Image.Resampling.NEAREST)
        if mode == 'grid':
            image = _apply_grid_overlay(image, width, height, scale)

    if tile > 1:
        tw, th = image.width, image.height
        tiled = Image.new(image.mode, (tw * tile, th * tile))
        for ty in range(tile):
            for tx in range(tile):
                tiled.paste(image, (tx * tw, ty * th))
        if tile_seam:
            draw = ImageDraw.Draw(tiled)
            seam_color = (220, 60, 60, 140) if tiled.mode == 'RGBA' else (220, 60, 60)
            for t in range(1, tile):
                draw.line([(t * tw, 0), (t * tw, th * tile - 1)], fill=seam_color)
                draw.line([(0, t * th), (tw * tile - 1, t * th)], fill=seam_color)
        image = tiled

    return image


def render_compare_image(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    scale: int | None = None,
    background: str | None = None,
    include_diff: bool = False,
    labels: tuple[str, str] = ('Before', 'After'),
):
    from PIL import Image, ImageDraw, ImageFont

    check(
        before['w'] == after['w'] and before['h'] == after['h'],
        'Cannot compare canvases of different dimensions',
    )
    eff_scale = scale or smart_work_scale(after['w'], after['h'])
    mode = 'plain' if background else 'checker'
    left_img = render_image(before, background=background, scale=eff_scale, mode=mode).convert('RGB')
    right_img = render_image(after, background=background, scale=eff_scale, mode=mode).convert('RGB')

    panels = [(labels[0], left_img), (labels[1], right_img)]
    diff_info = compute_diff(before, after)

    if include_diff:
        w, h = after['w'], after['h']
        changed_set = set(diff_info['changed_ids'])
        a_colors = _palette_rgba(after)
        diff_px: list[tuple[int, int, int]] = []
        for y0 in range(h):
            for x0 in range(w):
                cell_id = y0 * w + x0 + 1
                idx = after['grid'][y0][x0]
                if cell_id in changed_set:
                    diff_px.append((235, 58, 92))
                elif idx == 0:
                    diff_px.append(CHECKER_LIGHT if (x0 + y0) % 2 == 0 else CHECKER_DARK)
                else:
                    r, g, b = a_colors[idx][:3]
                    diff_px.append(((r + 220) // 2, (g + 220) // 2, (b + 220) // 2))
        diff_img = Image.new('RGB', (w, h))
        diff_img.putdata(diff_px)
        if eff_scale > 1:
            diff_img = diff_img.resize((w * eff_scale, h * eff_scale), Image.Resampling.NEAREST)
        panels.append((f"Diff ({diff_info['visual_changed']} px)", diff_img))

    pad = 12
    header = 26
    total_w = sum(img.width for _, img in panels) + pad * (len(panels) + 1)
    total_h = left_img.height + header + pad * 2
    canvas_img = Image.new('RGB', (total_w, total_h), (245, 246, 248))
    draw = ImageDraw.Draw(canvas_img)
    font = _load_font(13)
    x = pad
    for title, img in panels:
        draw.text((x, 7), title, fill=(32, 37, 45), font=font)
        draw.rectangle((x - 1, header + pad // 2 - 1, x + img.width, header + pad // 2 + img.height),
                       outline=(210, 214, 220))
        canvas_img.paste(img, (x, header + pad // 2))
        x += img.width + pad
    return canvas_img


def render_board_image(
    canvases: list[tuple[str, dict[str, Any]]],
    *,
    title: str = 'PixelPad Review Board',
    recommend_index: int | None = None,
    ref_image_path: Path | str | None = None,
    scale: int | None = None,
    background: str | None = None,
):
    """Compose a human-oriented modular review sheet from REAL existing stages.

    Note: If ref_image_path is given, it is strictly pasted unmodified as a
    display thumbnail for human visual comparison; PixelPad never reads,
    samples, or extracts colors/shapes from reference images.
    """
    from PIL import Image, ImageDraw, ImageFont

    check(1 <= len(canvases) <= 8, 'Board accepts 1..8 stage canvases')

    card_inner = 224
    card_w = card_inner + 32
    card_h = card_inner + 108
    pad = 18
    header_h = 46

    ref_card_w = card_w if ref_image_path else 0
    total_cards = len(canvases) + (1 if ref_image_path else 0)
    total_w = total_cards * card_w + (total_cards + 1) * pad
    total_h = header_h + card_h + pad * 2

    sheet = Image.new('RGB', (total_w, total_h), (250, 248, 243))
    draw = ImageDraw.Draw(sheet)
    title_font = _load_font(18)
    label_font = _load_font(14)
    meta_font = _load_font(12)

    draw.text((pad, 14), title, fill=(45, 38, 30), font=title_font)
    draw.line([(pad, header_h - 4), (total_w - pad, header_h - 4)], fill=(214, 200, 178))

    x = pad
    y_top = header_h + pad

    if ref_image_path:
        ref_path = Path(ref_image_path)
        check(ref_path.is_file(), f'Reference display image not found: {ref_path}')
        draw.rounded_rectangle((x, y_top, x + card_w, y_top + card_h), radius=8,
                               fill=(255, 255, 255), outline=(214, 205, 190))
        draw.text((x + 14, y_top + 12), 'Reference (display only)', fill=(80, 70, 58), font=label_font)
        with Image.open(ref_path) as ref_im:
            thumb = ref_im.convert('RGB')
            thumb.thumbnail((card_inner - 12, card_inner - 12), Image.Resampling.LANCZOS)
            tx = x + (card_w - thumb.width) // 2
            ty = y_top + 40 + (card_inner - thumb.height) // 2
            sheet.paste(thumb, (tx, ty))
        draw.text((x + 14, y_top + card_h - 28), ref_path.name[:28], fill=(120, 112, 102), font=meta_font)
        x += ref_card_w + pad

    mode = 'plain' if background else 'checker'
    for idx, (label, board) in enumerate(canvases, 1):
        is_rec = recommend_index == idx
        border = (196, 82, 46) if is_rec else (214, 205, 190)
        draw.rounded_rectangle(
            (x, y_top, x + card_w, y_top + card_h),
            radius=8,
            fill=(255, 255, 255),
            outline=border,
            width=2 if is_rec else 1,
        )
        draw.text((x + 14, y_top + 12), label, fill=(45, 38, 30), font=label_font)
        if is_rec:
            badge_x = x + card_w - 64
            draw.rounded_rectangle((badge_x, y_top + 10, x + card_w - 12, y_top + 30),
                                   radius=6, fill=(196, 82, 46))
            draw.text((badge_x + 10, y_top + 14), 'REC', fill=(255, 255, 255), font=meta_font)

        max_side = max(board['w'], board['h'])
        fit_scale = scale or max(1, min(16, (card_inner - 16) // max_side))
        while fit_scale > 1 and max(board['w'], board['h']) * fit_scale > card_inner:
            fit_scale -= 1
        preview = render_image(board, background=background, scale=fit_scale, mode=mode).convert('RGB')
        px = x + (card_w - preview.width) // 2
        py = y_top + 40 + (card_inner - preview.height) // 2
        draw.rectangle((px - 1, py - 1, px + preview.width, py + preview.height), outline=(224, 224, 224))
        sheet.paste(preview, (px, py))

        # Native 1x stamp in bottom-right of preview area (when small enough to fit cleanly)
        if board['w'] <= 64 and board['h'] <= 64:
            native = render_image(board, background=background, scale=1, mode=mode).convert('RGB')
            nx = x + card_w - native.width - 14
            ny = y_top + card_h - 60
            draw.rectangle((nx - 2, ny - 2, nx + native.width + 1, ny + native.height + 1),
                           outline=(180, 180, 180), fill=(255, 255, 255))
            sheet.paste(native, (nx, ny))

        info = canvas_info(board)
        used_hex = [entry['v'] for entry in info['palette'] if entry['i'] > 0 and entry['count'] > 0]
        sw_x = x + 14
        sw_y = y_top + card_h - 54
        if used_hex:
            sw_w = max(4, min(14, 150 // len(used_hex)))
            for hex_c in used_hex[:18]:
                draw.rectangle((sw_x, sw_y, sw_x + sw_w - 1, sw_y + 12), fill=parse_rgb(hex_c))
                sw_x += sw_w
        meta = f"{info['w']}x{info['h']} | {info['used_colors']} colors | {info['opaque_cells']} px"
        draw.text((x + 14, y_top + card_h - 28), meta, fill=(100, 95, 88), font=meta_font)
        x += card_w + pad

    return sheet


def save_png_atomic(image, target: Path | str) -> tuple[int, int]:
    out_path = Path(target)
    check(out_path.suffix.lower() == '.png', 'Output must end in .png')
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out_path.parent, suffix='.png', delete=False) as stream:
        tmp = Path(stream.name)
    try:
        image.save(tmp, format='PNG')
        os.replace(tmp, out_path)
    finally:
        tmp.unlink(missing_ok=True)
    return image.width, image.height


def image_to_png_bytes(image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()


def preview_dir_for(canvas_path: Path | str) -> Path:
    path = Path(canvas_path)
    return path.parent / '_preview' / path.stem


def clear_stale_previews(preview_dir: Path) -> None:
    if not preview_dir.exists():
        return
    for filename in (
        'latest-native.png',
        'latest-clean.png',
        'latest-checker.png',
        'latest-compare.png',
        'latest-focus.png',
    ):
        (preview_dir / filename).unlink(missing_ok=True)


def _write_preview_state(preview_dir: Path, payload: dict[str, Any]) -> None:
    preview_dir.mkdir(parents=True, exist_ok=True)
    state_path = preview_dir / 'state.json'
    data = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    with tempfile.NamedTemporaryFile(dir=preview_dir, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(data, encoding='utf-8')
        os.replace(tmp, state_path)
    finally:
        tmp.unlink(missing_ok=True)


def compute_focus_region(
    board: dict[str, Any],
    bbox: tuple[int, int, int, int] | None,
    visual_changed: int,
    padding: int = 2,
) -> tuple[int, int, int, int] | None:
    if not bbox or visual_changed <= 0:
        return None
    bx, by, bw, bh = bbox
    w, h = board['w'], board['h']
    # Only generate localized focus crop when change is localized and readable with numbers
    if visual_changed >= (w * h) * 0.6 and w * h > 256:
        return None
    left = max(1, bx - padding)
    top = max(1, by - padding)
    right = min(w, bx + bw - 1 + padding)
    bottom = min(h, by + bh - 1 + padding)
    rw = right - left + 1
    rh = bottom - top + 1
    if rw * rh > 256:
        return None
    if rw == w and rh == h and w * h <= 256:
        # On 16x16 full edits, skip redundant focus crop unless localized (< 40% cells)
        if visual_changed > (w * h) * 0.4:
            return None
    return (left, top, rw, rh)


def refresh_work_previews(
    canvas_path: Path | str,
    board: dict[str, Any],
    *,
    previous_board: dict[str, Any] | None = None,
    diff: dict[str, Any] | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    preview_dir = preview_dir_for(canvas_path)
    rev = int(board.get('rev', 0))

    # Always remove previous preview files first so stale images can never masquerade as current.
    clear_stale_previews(preview_dir)

    if not enabled:
        _write_preview_state(preview_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'previews_rendered': False,
            'reason': 'disabled',
            'files': {},
        })
        return {'files': {}, 'error': None}

    scale = smart_work_scale(board['w'], board['h'])
    generated: dict[str, str] = {}
    try:
        native_img = render_image(board, scale=1, mode='plain')
        clean_img = render_image(board, scale=scale, mode='plain')
        checker_img = render_image(board, scale=scale, mode='checker')

        native_path = preview_dir / 'latest-native.png'
        clean_path = preview_dir / 'latest-clean.png'
        checker_path = preview_dir / 'latest-checker.png'

        save_png_atomic(native_img, native_path)
        save_png_atomic(clean_img, clean_path)
        save_png_atomic(checker_img, checker_path)

        generated['native'] = str(native_path)
        generated['clean'] = str(clean_path)
        generated['checker'] = str(checker_path)

        if previous_board is not None and diff is not None and diff.get('visual_changed', 0) > 0:
            compare_img = render_compare_image(
                previous_board,
                board,
                scale=scale,
                include_diff=False,
                labels=(f"Prev (r{previous_board.get('rev', 0)})", f'Current (r{rev})'),
            )
            compare_path = preview_dir / 'latest-compare.png'
            save_png_atomic(compare_img, compare_path)
            generated['compare'] = str(compare_path)

            focus_region = compute_focus_region(board, diff.get('bbox'), diff['visual_changed'])
            if focus_region is not None:
                focus_img = render_image(
                    board,
                    scale=1,
                    mode='numbered',
                    region=focus_region,
                    allow_large_numbered=True,
                )
                focus_path = preview_dir / 'latest-focus.png'
                save_png_atomic(focus_img, focus_path)
                generated['focus'] = str(focus_path)

        _write_preview_state(preview_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'w': board['w'],
            'h': board['h'],
            'scale': scale,
            'previews_rendered': True,
            'files': generated,
        })
        return {'files': generated, 'error': None}
    except Exception as error:
        clear_stale_previews(preview_dir)
        _write_preview_state(preview_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'previews_rendered': False,
            'error': str(error),
            'files': {},
        })
        return {'files': {}, 'error': str(error)}
