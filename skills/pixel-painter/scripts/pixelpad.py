"""Indexed canvas. All coordinates and cell IDs start at 1. Colour 0 erases."""

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path


FORMAT = 'pixel-painter/1'
HISTORY = 20
STROKES = {
    'fill': 'IDS INDEX  (e.g. "1~3,9,12~17" 2)',
    'px': 'X Y INDEX',
    'row': 'Y X INDEX...  (e.g. 3 2 1 2*5 1)',
    'col': 'X Y INDEX...',
    'rect': 'X Y WIDTH HEIGHT INDEX',
    'colors': '"1=#B53542;2=#FBB244"  (replace or append palette entries)',
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def color(value):
    check(isinstance(value, str) and re.fullmatch(r'#[0-9A-Fa-f]{6}', value),
          f'Expected #RRGGBB, got {value!r}')
    return value.upper()


def set_colors(palette, spec):
    seen = set()
    for entry in spec.split(';'):
        key, separator, value = entry.strip().partition('=')
        check(separator and key.isdecimal(), f'Invalid palette assignment: {entry!r}')
        index = int(key)
        check(index not in seen, f'Duplicate palette index {index}')
        seen.add(index)
        if index == 0:
            check(value == 'transparent', 'Index 0 must stay transparent')
            continue
        check(index <= len(palette) and index < 256,
              f'Palette entries must be consecutive (next: {len(palette)}, maximum: 255)')
        item = {'i': index, 'v': color(value)}
        if index == len(palette):
            palette.append(item)
        else:
            palette[index] = item


def dimensions(width, height):
    check(all(type(side) is int and 1 <= side <= 128 for side in (width, height)),
          'Width and height must each be 1..128')


def new_canvas(size, spec):
    width, height = map(int, size.lower().replace('×', 'x').split('x'))
    dimensions(width, height)
    palette = [{'i': 0, 'v': 'transparent'}]
    if spec:
        set_colors(palette, spec)
    return {'format': FORMAT, 'w': width, 'h': height, 'palette': palette,
            'grid': [[0] * width for _ in range(height)], 'locked': False, 'undo': []}


def validate(board):
    width, height = board['w'], board['h']
    dimensions(width, height)
    palette = board['palette']
    check(isinstance(palette, list) and 1 <= len(palette) <= 256, 'Invalid palette size')
    for index, entry in enumerate(palette):
        check(entry['i'] == index, 'Palette indices must start at 0 and be consecutive')
        if index == 0:
            check(entry['v'] == 'transparent', 'Index 0 must be transparent')
        else:
            color(entry['v'])
    grid = board['grid']
    check(len(grid) == height and all(len(row) == width for row in grid), 'Grid size mismatch')
    check(all(type(value) is int and 0 <= value < len(palette) for row in grid for value in row),
          'Unknown palette index in grid')


def load(path):
    check(path.suffix.lower() == '.json', 'Input must be a pixelpad JSON canvas')
    board = json.loads(path.read_text(encoding='utf-8-sig'))
    validate(board)
    return board


def save(path, board, create=False):
    check(path.suffix.lower() == '.json', 'Canvas filename must end in .json')
    validate(board)
    board['name'] = path.stem
    data = json.dumps(board, ensure_ascii=False, separators=(',', ':')) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    if create:
        with path.open('x', encoding='utf-8') as stream:
            stream.write(data)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(data, encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def select_ids(spec, limit):
    selected = set()
    for group in spec.replace('，', ',').replace('～', '~').split(','):
        match = re.fullmatch(r'(\d+)(?:~(\d+))?', group.strip())
        check(match, f'Invalid cell selection: {group!r}. Use 1,3 or 1~3')
        start = int(match[1])
        end = int(match[2] or match[1])
        check(1 <= start <= end <= limit, f'Invalid range {group!r}, expected 1..{limit}')
        selected.update(range(start, end + 1))
    return sorted(selected)


def bounds(board, left, top, width, height):
    check(width > 0 and height > 0 and 1 <= left <= board['w'] - width + 1
          and 1 <= top <= board['h'] - height + 1,
          f"Area ({left},{top}) {width}x{height} is outside {board['w']}x{board['h']}")


def stroke(board, words):
    grid = board['grid']
    width = board['w']

    def paint(column, row, index):
        check(0 <= index < len(board['palette']), f'Unknown palette index {index}')
        if board['locked'] and bool(grid[row][column]) != bool(index):
            raise ValueError(f'Shape locked: cell {row * width + column + 1} cannot change opacity')
        grid[row][column] = index

    match words:
        case ['colors', spec]:
            set_colors(board['palette'], spec)
        case ['fill', spec, shade]:
            for cell in select_ids(spec, width * board['h']):
                row, column = divmod(cell - 1, width)
                paint(column, row, int(shade))
        case ['px', left, top, shade]:
            bounds(board, int(left), int(top), 1, 1)
            paint(int(left) - 1, int(top) - 1, int(shade))
        case ['rect', left, top, across, down, shade]:
            left, top, across, down = map(int, (left, top, across, down))
            bounds(board, left, top, across, down)
            for row in range(top - 1, top - 1 + down):
                for column in range(left - 1, left - 1 + across):
                    paint(column, row, int(shade))
        case ['row' | 'col' as direction, first, second, *tokens] if tokens:
            horizontal = direction == 'row'
            left, top = (int(second), int(first)) if horizontal else (int(first), int(second))
            indices = []
            for token in tokens:
                run = re.fullmatch(r'(\d+)(?:\*(\d+))?', token)
                check(run, f'Invalid colour run: {token!r}. Use INDEX or INDEX*COUNT')
                count = int(run[2] or 1)
                check(1 <= count <= 128 - len(indices), 'Empty or oversized row/column')
                indices.extend([int(run[1])] * count)
            bounds(board, left, top, len(indices) if horizontal else 1, 1 if horizontal else len(indices))
            for offset, index in enumerate(indices):
                paint(left - 1 + (offset if horizontal else 0), top - 1 + (0 if horizontal else offset), index)
        case _:
            raise ValueError('Expected a stroke: fill, px, row, col, rect or colors')


def edit(args, board):
    check(board.get('format') == FORMAT, 'Use fork to make an editable copy of this legacy canvas')
    if args.command == 'undo':
        check(1 <= args.steps <= len(board['undo']), f"Available undo steps: {len(board['undo'])}")
        for _ in range(args.steps):
            prior = board['undo'].pop()
            board['palette'] = prior['palette']
            for number, row in prior['rows']:
                board['grid'][number] = row
        save(args.canvas, board)
        print(f'Undone: {args.steps}')
        return

    before = [row.copy() for row in board['grid']]
    palette = board['palette'].copy()
    if args.command == 'batch':
        data = sys.stdin.read() if args.file == '-' else Path(args.file).read_text(encoding='utf-8-sig')
        for number, line in enumerate(data.lstrip('\ufeff').splitlines(), 1):
            if line.strip():
                try:
                    stroke(board, line.split())
                except ValueError as error:
                    raise ValueError(f'Line {number}: {error}') from error
    else:
        stroke(board, [args.command, *args.words])

    changed = [(number, row) for number, row in enumerate(before) if row != board['grid'][number]]
    cells = sum(old != new for number, row in changed for old, new in zip(row, board['grid'][number]))
    palette_changed = palette != board['palette']
    if args.dry_run:
        print('Dry run only.')
    elif changed or palette_changed:
        board['undo'].append({'rows': changed, 'palette': palette})
        board['undo'] = board['undo'][-HISTORY:]
        save(args.canvas, board)
    print(f'Changed indices: {cells}; palette changed: {palette_changed}')


def describe(board, spec=None):
    width, height = board['w'], board['h']
    grid = board['grid']
    if spec is not None:
        for cell in select_ids(spec, width * height):
            row, column = divmod(cell - 1, width)
            index = grid[row][column]
            print(f"{cell}: x={column+1} y={row+1} index={index} {board['palette'][index]['v']}")
        return
    counts = Counter(value for row in grid for value in row)
    print(f"{width}x{height} | locked={board.get('locked', False)} | undo={len(board.get('undo', []))}")
    for entry in board['palette']:
        index = entry['i']
        print(f"{index:3} {entry['v']:<11} {counts[index]:5} px")


def ink_for(rgb):
    def linear(channel):
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = map(linear, rgb)
    brightness = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return (255, 255, 255) if brightness < 0.179 else (0, 0, 0)


def numbered_view(board, region, colors, background):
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
            blank = (246, 248, 251) if (source_row + source_column) % 2 else (231, 237, 243)
            rgb = colors[index][:3] if index else background or blank
            ink = ink_for(rgb)
            line = tuple((7 * shade + mark) // 8 for shade, mark in zip(rgb, ink))
            start_x, start_y = column * cell_size, row * cell_size
            draw.rectangle((start_x, start_y, start_x + cell_size - 1, start_y + cell_size - 1), fill=rgb)
            draw.line([(start_x, start_y + cell_size - 1), (start_x, start_y),
                       (start_x + cell_size - 1, start_y)], fill=line)
            label = str(source_row * board['w'] + source_column + 1)
            center = (start_x + cell_size // 2, start_y + cell_size // 2)
            draw.text(center, label, font=font, anchor='mm', fill=ink)
    return image


def render(board, target, background, scale=1, mode='plain', region=None):
    from PIL import Image, ImageOps

    check(target.suffix.lower() == '.png', 'Output must end in .png')
    region = region or (1, 1, board['w'], board['h'])
    bounds(board, *region)
    left, top, width, height = region
    check(1 <= scale <= 64 and scale * max(width, height) <= 4096, 'Invalid scale: 1..64, max 4096 px per side')
    colors = [(0, 0, 0, 0)] + [(*bytes.fromhex(entry['v'][1:]), 255) for entry in board['palette'][1:]]
    background = tuple(bytes.fromhex(color(background)[1:])) if background else None
    if mode == 'numbered':
        check(scale == 1, 'Numbered cells are enlarged automatically; omit --scale')
        image = numbered_view(board, region, colors, background)
    else:
        image = Image.new('RGBA', (width, height))
        if mode == 'silhouette':
            colors = [(0, 0, 0, rgba[3]) for rgba in colors]
        image.putdata([colors[index] for row in board['grid'][top-1:top-1+height]
                       for index in row[left-1:left-1+width]])
        if mode == 'gray':
            alpha = image.getchannel('A')
            image = ImageOps.grayscale(image)
            image = image.convert('RGBA')
            image.putalpha(alpha)
        if background:
            page = Image.new('RGB', image.size, background)
            page.paste(image, mask=image.getchannel('A'))
            image = page
        if scale > 1:
            image = image.resize((width * scale, height * scale), Image.Resampling.NEAREST)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format='PNG')
    print(f'{target} ({image.width}x{image.height})')


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)

    def command(name, summary):
        sub = commands.add_parser(name, help=summary, description=summary)
        sub.add_argument('canvas', type=Path, help='Path to a .json canvas')
        return sub

    create = command('new', 'New transparent canvas. Index 0 is reserved.')
    create.add_argument('--size', default='16x16')
    create.add_argument('--palette', help='"1=#C13436;2=#FBB244"')
    branch = command('fork', 'Independent copy, optionally preserving the opaque mask')
    branch.add_argument('destination', type=Path)
    branch.add_argument('--lock-shape', action='store_true')
    for name, summary in STROKES.items():
        sub = command(name, summary)
        sub.add_argument('words', nargs='+', metavar='VALUE')
        sub.add_argument('--dry-run', action='store_true')
    batch = command('batch', 'Apply one stroke per line as a single undoable edit')
    batch.add_argument('file', help='UTF-8 text file, or - for stdin')
    batch.add_argument('--dry-run', action='store_true')
    command('undo', 'Undo one or more edits').add_argument('steps', type=int, nargs='?', default=1)
    command('get', 'Read IDs, coordinates and colours').add_argument('ids')
    command('info', 'Inspect palette, counts, lock and undo depth')
    view = command('view', 'Render a preview without changing the canvas')
    view.add_argument('output', type=Path)
    view.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'WIDTH', 'HEIGHT'))
    modes = view.add_mutually_exclusive_group()
    for mode in ('numbered', 'gray', 'silhouette'):
        modes.add_argument('--' + mode, dest='mode', action='store_const', const=mode)
    export = command('export', 'Write native PNG and enlarged preview beside the canvas')
    export.add_argument('--numbered', action='store_true', help='Also export a full numbered preview')
    for sub, scale in ((view, 1), (export, 16)):
        sub.add_argument('--scale', type=int, default=scale)
        sub.add_argument('--bg', help='"#RRGGBB"; default: transparent, checker for numbered cells')
    return parser.parse_args()


def main():
    args = arguments()
    path = args.canvas
    if args.command == 'new':
        save(path, new_canvas(args.size, args.palette), create=True)
        return
    board = load(path)
    if args.command == 'fork':
        copy = {key: board[key] for key in ('w', 'h', 'palette', 'grid')}
        copy.update(format=FORMAT, locked=args.lock_shape, undo=[])
        save(args.destination, copy, create=True)
    elif args.command in ('info', 'get'):
        describe(board, getattr(args, 'ids', None))
    elif args.command == 'view':
        render(board, args.output, args.bg, args.scale, args.mode or 'plain', args.region)
    elif args.command == 'export':
        check(args.scale > 1, 'Preview scale must be greater than 1')
        render(board, path.with_name(f'{path.stem}-{args.scale}x.png'), args.bg, args.scale)
        render(board, path.with_suffix('.png'), args.bg)
        if args.numbered:
            render(board, path.with_name(f'{path.stem}-numbered.png'), args.bg, mode='numbered')
    else:
        edit(args, board)


if __name__ == '__main__':
    try:
        main()
    except ImportError as error:
        sys.exit(f'PNG export requires Pillow >= 10.1: {error}')
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(f'pixelpad: {error}')
