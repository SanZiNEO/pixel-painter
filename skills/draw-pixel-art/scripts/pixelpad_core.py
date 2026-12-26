"""PixelPad v2 unified semantic canvas core (format: pixelpad/2).

Single source of truth architecture:
- Authoritative canvas JSON (<name>.json):
    width, height, palette, grid, objects, owners, design, state
- Derived data (bbox, pixel counts, used colors, children):
    always computed dynamically, never redundantly stored.
- Working state (<dir>/_pixelpad/<stem>/history.json & previews):
    separated from formal canvas JSON; validated against state.rev.

All coordinates and global cell IDs are 1-based (top-left origin, row-major).
Palette index 0 is always "transparent"; indices 1..255 are opaque #RRGGBB.
Zero third-party dependencies (Pillow lives strictly in pixelpad_render.py).
"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any


FORMAT = 'pixelpad/2'
HISTORY_LIMIT = 20
MAX_SIDE = 128

VALID_KINDS = ('part', 'group', 'instance', 'effect')
VALID_STAGES = ('composition', 'foundation', 'color', 'refine', 'outline', 'final')
RESERVED_OBJ_IDS = frozenset({'none', 'all', 'unassigned'})
OBJ_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')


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


def validate_dimensions(width: Any, height: Any) -> None:
    check(
        type(width) is int and type(height) is int and 1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE,
        f'Width and height must each be 1..{MAX_SIDE}',
    )


def parse_size(size: str) -> tuple[int, int]:
    parts = size.lower().replace('×', 'x').split('x')
    check(
        len(parts) == 2 and all(p.strip().isdecimal() for p in parts),
        f'Invalid size {size!r}; expected WIDTHxHEIGHT (e.g. 16x16 or 32x24)',
    )
    width, height = int(parts[0].strip()), int(parts[1].strip())
    validate_dimensions(width, height)
    return width, height


def validate_obj_id(obj_id: str) -> str:
    check(
        isinstance(obj_id, str) and bool(OBJ_ID_RE.fullmatch(obj_id)) and obj_id not in RESERVED_OBJ_IDS,
        f'Invalid object ID {obj_id!r}. Use 1..32 lowercase chars [a-z0-9_-] starting with letter/digit.',
    )
    return obj_id


def default_design() -> dict[str, Any]:
    return {
        'goal': '',
        'stage': 'foundation',
        'must_keep': [],
        'features': [],
        'composition': '',
        'relations': [],
        'todo': [],
    }


def set_colors(palette: list[str], spec: str) -> None:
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
        hex_val = normalize_color(value.strip())
        if index == len(palette):
            palette.append(hex_val)
        else:
            palette[index] = hex_val


def create_canvas(
    size: str = '16x16',
    palette_spec: str | None = None,
    *,
    goal: str = '',
    stage: str = 'foundation',
) -> dict[str, Any]:
    width, height = parse_size(size)
    check(stage in VALID_STAGES, f'Invalid stage {stage!r}; choose from {", ".join(VALID_STAGES)}')
    palette: list[str] = ['transparent']
    if palette_spec:
        set_colors(palette, palette_spec)
    design = default_design()
    design['goal'] = goal.strip()
    design['stage'] = stage
    return {
        'format': FORMAT,
        'width': width,
        'height': height,
        'palette': palette,
        'grid': [[0] * width for _ in range(height)],
        'objects': {},
        'owners': None,
        'design': design,
        'state': {'rev': 0, 'locked': False},
    }


def _check_acyclic_parents(objects: dict[str, dict[str, Any]]) -> None:
    for obj_id in objects:
        seen: set[str] = set()
        curr: str | None = obj_id
        while curr is not None:
            check(curr not in seen, f'Cycle detected in object parent chain involving {curr!r}')
            seen.add(curr)
            parent = objects[curr].get('parent')
            if parent is not None:
                check(parent in objects, f'Object {curr!r} references missing parent {parent!r}')
            curr = parent


def validate_canvas(doc: dict[str, Any]) -> None:
    check(isinstance(doc, dict), 'Canvas JSON must be an object')
    fmt = doc.get('format')
    check(
        fmt == FORMAT,
        f"Unsupported canvas format {fmt!r} (expected {FORMAT!r}). Create a new canvas with 'create'.",
    )
    width, height = doc.get('width'), doc.get('height')
    validate_dimensions(width, height)

    palette = doc.get('palette')
    check(isinstance(palette, list) and 1 <= len(palette) <= 256, 'Invalid palette size')
    check(palette[0] == 'transparent', 'Palette index 0 must be "transparent"')
    for idx in range(1, len(palette)):
        normalize_color(palette[idx])

    grid = doc.get('grid')
    check(
        isinstance(grid, list) and len(grid) == height
        and all(isinstance(row, list) and len(row) == width for row in grid),
        'Grid size mismatch',
    )
    check(
        all(type(v) is int and 0 <= v < len(palette) for row in grid for v in row),
        'Unknown palette index in grid',
    )

    objects = doc.get('objects')
    check(isinstance(objects, dict), 'objects must be a mapping')
    slots: set[int] = set()
    for obj_id, meta in objects.items():
        validate_obj_id(obj_id)
        check(isinstance(meta, dict), f'Object {obj_id!r} must be an object')
        slot = meta.get('slot')
        check(type(slot) is int and slot >= 1 and slot not in slots, f'Invalid or duplicate slot on object {obj_id!r}')
        slots.add(slot)
        kind = meta.get('kind', 'part')
        check(kind in VALID_KINDS, f'Invalid kind {kind!r} on object {obj_id!r}')
        z = meta.get('z')
        check(z is None or type(z) is int, f'Invalid z value on object {obj_id!r}')
        check(isinstance(meta.get('locked', False), bool), f'Invalid locked flag on object {obj_id!r}')
    _check_acyclic_parents(objects)

    owners = doc.get('owners')
    if owners is not None:
        check(
            isinstance(owners, list) and len(owners) == height
            and all(isinstance(row, list) and len(row) == width for row in owners),
            'Owners grid size mismatch',
        )
        for y0 in range(height):
            g_row = grid[y0]
            o_row = owners[y0]
            for x0 in range(width):
                slot = o_row[x0]
                check(type(slot) is int and (slot == 0 or slot in slots),
                      f'Unknown owner slot {slot} at ({x0 + 1},{y0 + 1})')
                check(not (g_row[x0] == 0 and slot != 0),
                      f'Transparent cell ({x0 + 1},{y0 + 1}) cannot retain semantic owner slot {slot}')

    design = doc.get('design')
    check(isinstance(design, dict), 'design must be an object')
    stage = design.get('stage', 'foundation')
    check(stage in VALID_STAGES, f'Invalid design.stage {stage!r}')

    state = doc.get('state')
    check(isinstance(state, dict), 'state must be an object')
    check(type(state.get('rev')) is int and state['rev'] >= 0, 'state.rev must be a non-negative integer')
    check(isinstance(state.get('locked'), bool), 'state.locked must be a boolean')


def _compact_owners(doc: dict[str, Any]) -> None:
    owners = doc.get('owners')
    if owners is None:
        return
    if not any(v != 0 for row in owners for v in row):
        doc['owners'] = None


def _ensure_owners(doc: dict[str, Any]) -> list[list[int]]:
    if doc['owners'] is None:
        doc['owners'] = [[0] * doc['width'] for _ in range(doc['height'])]
    return doc['owners']


def _slot_to_id(doc: dict[str, Any]) -> dict[int, str]:
    return {meta['slot']: obj_id for obj_id, meta in doc['objects'].items()}


def _next_slot(doc: dict[str, Any]) -> int:
    if not doc['objects']:
        return 1
    return max(meta['slot'] for meta in doc['objects'].values()) + 1


def _descendant_ids(doc: dict[str, Any], root_id: str) -> list[str]:
    check(root_id in doc['objects'], f'Unknown object {root_id!r}')
    children_map: dict[str | None, list[str]] = {}
    for oid, meta in doc['objects'].items():
        children_map.setdefault(meta.get('parent'), []).append(oid)
    out: list[str] = []
    stack = [root_id]
    while stack:
        curr = stack.pop()
        out.append(curr)
        stack.extend(reversed(children_map.get(curr, [])))
    return out


# ---------------------------------------------------------------------------
# Storage & Sidecar Working Directory
# ---------------------------------------------------------------------------

def work_dir_for(canvas_path: Path | str) -> Path:
    path = Path(canvas_path)
    return path.parent / '_pixelpad' / path.stem


def history_path_for(canvas_path: Path | str) -> Path:
    return work_dir_for(canvas_path) / 'history.json'


def load_canvas(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    check(target.suffix.lower() == '.json', 'Canvas path must end with .json')
    doc = json.loads(target.read_text(encoding='utf-8-sig'))
    validate_canvas(doc)
    return doc


def save_canvas(path: Path | str, doc: dict[str, Any], *, create: bool = False) -> None:
    target = Path(path)
    check(target.suffix.lower() == '.json', 'Canvas path must end with .json')
    _compact_owners(doc)
    validate_canvas(doc)
    data = json.dumps(doc, ensure_ascii=False, separators=(',', ':')) + '\n'
    target.parent.mkdir(parents=True, exist_ok=True)
    if create:
        with target.open('x', encoding='utf-8') as stream:
            stream.write(data)
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(data, encoding='utf-8')
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _snapshot_of(doc: dict[str, Any], summary: str = '') -> dict[str, Any]:
    return {
        'rev': doc['state']['rev'],
        'locked': doc['state']['locked'],
        'palette': list(doc['palette']),
        'grid': [row.copy() for row in doc['grid']],
        'objects': copy.deepcopy(doc['objects']),
        'owners': [row.copy() for row in doc['owners']] if doc['owners'] is not None else None,
        'design': copy.deepcopy(doc['design']),
        'summary': summary,
    }


def _restore_snapshot(doc: dict[str, Any], snap: dict[str, Any], new_rev: int) -> dict[str, Any]:
    restored = {
        'format': FORMAT,
        'width': doc['width'],
        'height': doc['height'],
        'palette': list(snap['palette']),
        'grid': [row.copy() for row in snap['grid']],
        'objects': copy.deepcopy(snap['objects']),
        'owners': [row.copy() for row in snap['owners']] if snap['owners'] is not None else None,
        'design': copy.deepcopy(snap['design']),
        'state': {'rev': new_rev, 'locked': bool(snap['locked'])},
    }
    _compact_owners(restored)
    validate_canvas(restored)
    return restored


def load_history(canvas_path: Path | str, expected_rev: int) -> list[dict[str, Any]]:
    hpath = history_path_for(canvas_path)
    if not hpath.is_file():
        return []
    try:
        payload = json.loads(hpath.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return []
    if payload.get('format') != FORMAT or payload.get('head_rev') != expected_rev:
        return []
    entries = payload.get('entries')
    return entries if isinstance(entries, list) else []


def save_history(canvas_path: Path | str, head_rev: int, entries: list[dict[str, Any]]) -> None:
    hpath = history_path_for(canvas_path)
    hpath.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'format': FORMAT,
        'head_rev': head_rev,
        'entries': entries[-HISTORY_LIMIT:],
    }
    data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n'
    with tempfile.NamedTemporaryFile(dir=hpath.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(data, encoding='utf-8')
        os.replace(tmp, hpath)
    finally:
        tmp.unlink(missing_ok=True)


def clear_history(canvas_path: Path | str) -> None:
    history_path_for(canvas_path).unlink(missing_ok=True)


def clone_canvas(
    doc: dict[str, Any],
    *,
    lock_shape: bool | None = None,
    stage: str | None = None,
) -> dict[str, Any]:
    cloned = copy.deepcopy(doc)
    cloned['state'] = {
        'rev': 0,
        'locked': doc['state']['locked'] if lock_shape is None else bool(lock_shape),
    }
    if stage is not None:
        check(stage in VALID_STAGES, f'Invalid stage {stage!r}')
        cloned['design']['stage'] = stage
    _compact_owners(cloned)
    validate_canvas(cloned)
    return cloned


# ---------------------------------------------------------------------------
# Selectors, Derived Info, and Diff
# ---------------------------------------------------------------------------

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


def select_cells(doc: dict[str, Any], selector: str) -> list[tuple[int, int]]:
    """Resolve cell IDs or semantic selector to sorted 1-based (x, y) coords.

    Supported selectors:
      - "119~121,136"      : global cell IDs / ranges
      - "obj:<id>"         : pixels owned directly by object <id>
      - "tree:<id>"        : pixels owned by <id> and all its descendants
      - "unassigned"       : opaque pixels with no semantic owner
      - "color:<idx>"      : pixels currently using palette index <idx>
      - "all"              : all opaque pixels on the canvas
    """
    w, h = doc['width'], doc['height']
    grid = doc['grid']
    owners = doc['owners']
    sel = selector.strip()

    if sel.startswith('obj:'):
        oid = sel[4:].strip()
        check(oid in doc['objects'], f'Unknown object {oid!r}')
        if owners is None:
            return []
        slot = doc['objects'][oid]['slot']
        return [(x0 + 1, y0 + 1) for y0 in range(h) for x0 in range(w) if owners[y0][x0] == slot]

    if sel.startswith('tree:'):
        oid = sel[5:].strip()
        desc = _descendant_ids(doc, oid)
        if owners is None:
            return []
        slots = {doc['objects'][d]['slot'] for d in desc}
        return [(x0 + 1, y0 + 1) for y0 in range(h) for x0 in range(w) if owners[y0][x0] in slots]

    if sel == 'unassigned':
        return [
            (x0 + 1, y0 + 1)
            for y0 in range(h)
            for x0 in range(w)
            if grid[y0][x0] != 0 and (owners is None or owners[y0][x0] == 0)
        ]

    if sel.startswith('color:'):
        raw_idx = sel[6:].strip()
        check(raw_idx.isdecimal(), f'Invalid color selector {sel!r}')
        idx = int(raw_idx)
        check(0 <= idx < len(doc['palette']), f'Unknown palette index {idx}')
        return [(x0 + 1, y0 + 1) for y0 in range(h) for x0 in range(w) if grid[y0][x0] == idx]

    if sel == 'all':
        return [(x0 + 1, y0 + 1) for y0 in range(h) for x0 in range(w) if grid[y0][x0] != 0]

    coords = []
    for cell_id in select_ids(sel, w * h):
        y0, x0 = divmod(cell_id - 1, w)
        coords.append((x0 + 1, y0 + 1))
    return coords


def check_bounds(doc: dict[str, Any], left: int, top: int, width: int, height: int) -> None:
    check(
        width > 0 and height > 0 and 1 <= left <= doc['width'] - width + 1
        and 1 <= top <= doc['height'] - height + 1,
        f"Area ({left},{top}) {width}x{height} is outside {doc['width']}x{doc['height']}",
    )


def derive_object_stats(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    w, h = doc['width'], doc['height']
    grid = doc['grid']
    owners = doc['owners']
    slot_map = _slot_to_id(doc)

    direct_coords: dict[str, list[tuple[int, int]]] = {oid: [] for oid in doc['objects']}
    direct_colors: dict[str, set[int]] = {oid: set() for oid in doc['objects']}
    children: dict[str, list[str]] = {oid: [] for oid in doc['objects']}

    for oid, meta in doc['objects'].items():
        parent = meta.get('parent')
        if parent in children:
            children[parent].append(oid)

    if owners is not None:
        for y0 in range(h):
            o_row = owners[y0]
            g_row = grid[y0]
            for x0 in range(w):
                slot = o_row[x0]
                if slot != 0:
                    oid = slot_map[slot]
                    direct_coords[oid].append((x0 + 1, y0 + 1))
                    direct_colors[oid].add(g_row[x0])

    def _bbox(coords: list[tuple[int, int]]) -> tuple[int, int, int, int] | None:
        if not coords:
            return None
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        return (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

    stats: dict[str, dict[str, Any]] = {}
    for oid, meta in doc['objects'].items():
        desc = _descendant_ids(doc, oid)
        tree_coords = [c for d in desc for c in direct_coords[d]]
        tree_colors = sorted({col for d in desc for col in direct_colors[d]})
        stats[oid] = {
            'id': oid,
            'name': meta.get('name', oid),
            'kind': meta.get('kind', 'part'),
            'parent': meta.get('parent'),
            'role': meta.get('role', ''),
            'z': meta.get('z'),
            'locked': bool(meta.get('locked', False)),
            'notes': meta.get('notes', ''),
            'children': children[oid],
            'pixel_count': len(direct_coords[oid]),
            'tree_pixel_count': len(tree_coords),
            'bbox': _bbox(direct_coords[oid]),
            'tree_bbox': _bbox(tree_coords),
            'used_colors': sorted(direct_colors[oid]),
            'tree_colors': tree_colors,
        }
    return stats


def object_focus_region(doc: dict[str, Any], obj_id: str, padding: int = 2) -> tuple[int, int, int, int]:
    stats = derive_object_stats(doc)
    check(obj_id in stats, f'Unknown object {obj_id!r}')
    info = stats[obj_id]
    bbox = info['tree_bbox'] or info['bbox']
    check(bbox is not None, f'Object {obj_id!r} currently owns 0 pixels')
    bx, by, bw, bh = bbox
    left = max(1, bx - padding)
    top = max(1, by - padding)
    right = min(doc['width'], bx + bw - 1 + padding)
    bottom = min(doc['height'], by + bh - 1 + padding)
    return (left, top, right - left + 1, bottom - top + 1)


def compute_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    check(
        before['width'] == after['width'] and before['height'] == after['height'],
        f"Canvas sizes differ: {before['width']}x{before['height']} vs {after['width']}x{after['height']}",
    )
    w, h = after['width'], after['height']
    b_pal = before['palette']
    a_pal = after['palette']
    b_own = before['owners']
    a_own = after['owners']
    b_s2i = _slot_to_id(before)
    a_s2i = _slot_to_id(after)

    index_changed = 0
    shape_changed = 0
    owner_changed = 0
    visual_cells: list[tuple[int, int]] = []
    visual_ids: list[int] = []
    touched_objects: set[str] = set()

    for y0 in range(h):
        b_row = before['grid'][y0]
        a_row = after['grid'][y0]
        for x0 in range(w):
            bi, ai = b_row[x0], a_row[x0]
            if bi != ai:
                index_changed += 1
            if bool(bi) != bool(ai):
                shape_changed += 1
            bo = b_s2i.get(b_own[y0][x0], '') if b_own is not None else ''
            ao = a_s2i.get(a_own[y0][x0], '') if a_own is not None else ''
            if bo != ao:
                owner_changed += 1
                if bo:
                    touched_objects.add(bo)
                if ao:
                    touched_objects.add(ao)
            if b_pal[bi] != a_pal[ai]:
                visual_cells.append((x0 + 1, y0 + 1))
                visual_ids.append(y0 * w + x0 + 1)
                if ao:
                    touched_objects.add(ao)
                elif bo:
                    touched_objects.add(bo)

    bbox: tuple[int, int, int, int] | None = None
    if visual_cells:
        xs = [c[0] for c in visual_cells]
        ys = [c[1] for c in visual_cells]
        bbox = (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

    return {
        'index_changed': index_changed,
        'visual_changed': len(visual_cells),
        'shape_changed': shape_changed,
        'owner_changed': owner_changed,
        'palette_changed': before['palette'] != after['palette'],
        'objects_changed': before['objects'] != after['objects'],
        'design_changed': before['design'] != after['design'],
        'bbox': bbox,
        'changed_ids': visual_ids,
        'touched_objects': sorted(touched_objects),
    }


def canvas_status(doc: dict[str, Any], undo_depth: int = 0) -> dict[str, Any]:
    w, h = doc['width'], doc['height']
    counts = Counter(v for row in doc['grid'] for v in row)
    opaque = w * h - counts[0]
    unassigned = sum(
        1
        for y0 in range(h)
        for x0 in range(w)
        if doc['grid'][y0][x0] != 0 and (doc['owners'] is None or doc['owners'][y0][x0] == 0)
    )
    palette_rows = [{'i': idx, 'v': val, 'count': counts[idx]} for idx, val in enumerate(doc['palette'])]
    return {
        'format': FORMAT,
        'width': w,
        'height': h,
        'rev': doc['state']['rev'],
        'locked': doc['state']['locked'],
        'stage': doc['design'].get('stage', 'foundation'),
        'undo_depth': undo_depth,
        'opaque_cells': opaque,
        'unassigned_cells': unassigned,
        'total_cells': w * h,
        'used_colors': sum(1 for item in palette_rows if item['i'] > 0 and item['count'] > 0),
        'palette': palette_rows,
        'design': doc['design'],
        'objects': derive_object_stats(doc),
    }


def query_cells(doc: dict[str, Any], spec: str) -> list[dict[str, Any]]:
    w, h = doc['width'], doc['height']
    grid = doc['grid']
    owners = doc['owners']
    slot_map = _slot_to_id(doc)
    out = []
    for cell_id in select_ids(spec, w * h):
        y0, x0 = divmod(cell_id - 1, w)
        idx = grid[y0][x0]
        owner_slot = owners[y0][x0] if owners is not None else 0
        out.append({
            'id': cell_id,
            'x': x0 + 1,
            'y': y0 + 1,
            'index': idx,
            'color': doc['palette'][idx],
            'obj': slot_map.get(owner_slot),
        })
    return out


# ---------------------------------------------------------------------------
# Object & Design Operations (in-memory on doc)
# ---------------------------------------------------------------------------

def upsert_object(
    doc: dict[str, Any],
    obj_id: str,
    *,
    name: str | None = None,
    parent: str | None = ...,  # type: ignore[assignment]
    kind: str | None = None,
    role: str | None = None,
    z: int | None = ...,  # type: ignore[assignment]
    notes: str | None = None,
    locked: bool | None = None,
) -> dict[str, Any]:
    validate_obj_id(obj_id)
    if obj_id not in doc['objects']:
        doc['objects'][obj_id] = {
            'slot': _next_slot(doc),
            'name': name if name is not None else obj_id,
            'kind': kind if kind is not None else 'part',
            'parent': None if parent is ... else (None if parent in ('', 'none') else parent),
            'role': role if role is not None else '',
            'z': None if z is ... else z,
            'locked': bool(locked) if locked is not None else False,
            'notes': notes if notes is not None else '',
        }
    else:
        entry = doc['objects'][obj_id]
        if name is not None:
            entry['name'] = name
        if kind is not None:
            check(kind in VALID_KINDS, f'Invalid kind {kind!r}')
            entry['kind'] = kind
        if parent is not ...:
            entry['parent'] = None if parent in (None, '', 'none') else parent
        if role is not None:
            entry['role'] = role
        if z is not ...:
            entry['z'] = z
        if notes is not None:
            entry['notes'] = notes
        if locked is not None:
            entry['locked'] = bool(locked)

    check(doc['objects'][obj_id]['kind'] in VALID_KINDS, f"Invalid kind {doc['objects'][obj_id]['kind']!r}")
    _check_acyclic_parents(doc['objects'])
    return doc['objects'][obj_id]


def rename_object(doc: dict[str, Any], old_id: str, new_id: str) -> None:
    check(old_id in doc['objects'], f'Unknown object {old_id!r}')
    validate_obj_id(new_id)
    check(new_id not in doc['objects'], f'Object {new_id!r} already exists')
    doc['objects'][new_id] = doc['objects'].pop(old_id)
    for meta in doc['objects'].values():
        if meta.get('parent') == old_id:
            meta['parent'] = new_id


def delete_object(doc: dict[str, Any], obj_id: str, *, erase_pixels: bool = False) -> None:
    check(obj_id in doc['objects'], f'Unknown object {obj_id!r}')
    meta = doc['objects'][obj_id]
    check(not meta.get('locked', False), f'Object {obj_id!r} is locked; unlock before deleting')
    slot = meta['slot']
    parent = meta.get('parent')

    if erase_pixels:
        check(not doc['state']['locked'], 'Canvas shape is locked; cannot erase object pixels')

    # Re-parent direct children to this object's parent so hierarchy stays intact.
    for other_id, other_meta in doc['objects'].items():
        if other_meta.get('parent') == obj_id:
            other_meta['parent'] = parent

    owners = doc['owners']
    if owners is not None:
        for y0 in range(doc['height']):
            for x0 in range(doc['width']):
                if owners[y0][x0] == slot:
                    owners[y0][x0] = 0
                    if erase_pixels:
                        doc['grid'][y0][x0] = 0
    del doc['objects'][obj_id]
    _compact_owners(doc)


def move_object(doc: dict[str, Any], obj_id: str, dx: int, dy: int, *, include_children: bool = False) -> int:
    check(not doc['state']['locked'], 'Canvas shape is locked; cannot move object')
    ids = _descendant_ids(doc, obj_id) if include_children or doc['objects'].get(obj_id, {}).get('kind') == 'group' else [obj_id]
    for oid in ids:
        check(oid in doc['objects'], f'Unknown object {oid!r}')
        check(not doc['objects'][oid].get('locked', False), f'Object {oid!r} is locked')

    if dx == 0 and dy == 0:
        return 0
    owners = doc['owners']
    if owners is None:
        return 0

    moving_slots = {doc['objects'][oid]['slot'] for oid in ids}
    slot_map = _slot_to_id(doc)
    w, h = doc['width'], doc['height']
    grid = doc['grid']

    cells: list[tuple[int, int, int, int]] = []
    for y0 in range(h):
        for x0 in range(w):
            if owners[y0][x0] in moving_slots:
                cells.append((x0, y0, grid[y0][x0], owners[y0][x0]))

    if not cells:
        return 0

    # Validate destinations before mutating anything.
    for x0, y0, _, _ in cells:
        nx, ny = x0 + dx, y0 + dy
        check(0 <= nx < w and 0 <= ny < h,
              f'Move ({dx},{dy}) pushes object {obj_id!r} cell ({x0 + 1},{y0 + 1}) outside {w}x{h}')
        dest_slot = owners[ny][nx]
        if dest_slot != 0 and dest_slot not in moving_slots:
            dest_oid = slot_map[dest_slot]
            check(not doc['objects'][dest_oid].get('locked', False),
                  f'Move collides with locked object {dest_oid!r} at ({nx + 1},{ny + 1})')

    # Clear source then write destinations.
    for x0, y0, _, _ in cells:
        grid[y0][x0] = 0
        owners[y0][x0] = 0
    for x0, y0, col_idx, slot in cells:
        grid[y0 + dy][x0 + dx] = col_idx
        owners[y0 + dy][x0 + dx] = slot if col_idx != 0 else 0
    return len(cells)


# ---------------------------------------------------------------------------
# Unified Atomic Paint Engine
# ---------------------------------------------------------------------------

def parse_stroke_line(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith('#'):
        return []
    try:
        return shlex.split(stripped)
    except ValueError:
        return stripped.split()


def _parse_kv_args(tokens: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for tok in tokens:
        key, sep, val = tok.partition('=')
        check(bool(sep) and bool(key), f'Expected key=value token, got {tok!r}')
        out[key.strip()] = val.strip()
    return out


def apply_stroke(doc: dict[str, Any], words: list[str], active_obj: str | None) -> str | None:
    """Apply one unified stroke to doc in-place. Returns updated active_obj."""
    grid = doc['grid']
    w = doc['width']
    slot_map = _slot_to_id(doc)

    def paint_cell(x0: int, y0: int, index: int, target_obj: str | None) -> None:
        check(0 <= index < len(doc['palette']), f'Unknown palette index {index}')
        cur_idx = grid[y0][x0]
        if doc['state']['locked'] and bool(cur_idx) != bool(index):
            raise ValueError(f'Shape locked: cell {y0 * w + x0 + 1} cannot change opacity')

        cur_slot = doc['owners'][y0][x0] if doc['owners'] is not None else 0
        if cur_slot != 0:
            cur_oid = slot_map[cur_slot]
            if doc['objects'][cur_oid].get('locked', False):
                raise ValueError(f'Object {cur_oid!r} is locked at cell {y0 * w + x0 + 1}')

        if target_obj is not None:
            check(target_obj in doc['objects'], f'Unknown object {target_obj!r}')
            if doc['objects'][target_obj].get('locked', False):
                raise ValueError(f'Object {target_obj!r} is locked')

        grid[y0][x0] = index
        if index == 0:
            if doc['owners'] is not None:
                doc['owners'][y0][x0] = 0
        elif target_obj is not None:
            owners = _ensure_owners(doc)
            owners[y0][x0] = doc['objects'][target_obj]['slot']

    match words:
        case ['colors', *rest] if rest:
            set_colors(doc['palette'], ' '.join(rest))
            return active_obj

        case ['obj', target, *kv]:
            if target == 'none':
                check(not kv, 'obj none takes no attributes')
                return None
            attrs = _parse_kv_args(kv)
            z_val: Any = ...
            if 'z' in attrs:
                z_val = None if attrs['z'] in ('', 'none') else int(attrs['z'])
            upsert_object(
                doc,
                target,
                name=attrs.get('name'),
                parent=attrs['parent'] if 'parent' in attrs else ...,
                kind=attrs.get('kind'),
                role=attrs.get('role'),
                z=z_val,
                notes=attrs.get('notes'),
            )
            return target

        case ['px', left, top, shade]:
            lx, ty = int(left), int(top)
            check_bounds(doc, lx, ty, 1, 1)
            paint_cell(lx - 1, ty - 1, int(shade), active_obj)
            return active_obj

        case ['fill', selector, shade]:
            idx = int(shade)
            for lx, ty in select_cells(doc, selector):
                paint_cell(lx - 1, ty - 1, idx, active_obj)
            return active_obj

        case ['erase', selector]:
            for lx, ty in select_cells(doc, selector):
                paint_cell(lx - 1, ty - 1, 0, None)
            return active_obj

        case ['replace', selector, from_shade, to_shade]:
            src_idx, dst_idx = int(from_shade), int(to_shade)
            check(0 <= src_idx < len(doc['palette']), f'Unknown palette index {src_idx}')
            check(0 <= dst_idx < len(doc['palette']), f'Unknown palette index {dst_idx}')
            coords = (
                [(x0 + 1, y0 + 1) for y0 in range(doc['height']) for x0 in range(w)]
                if selector.strip() == 'all'
                else select_cells(doc, selector)
            )
            for lx, ty in coords:
                if grid[ty - 1][lx - 1] == src_idx:
                    paint_cell(lx - 1, ty - 1, dst_idx, active_obj)
            return active_obj

        case ['assign', selector, target]:
            if target == 'none':
                target_slot = 0
            else:
                if target not in doc['objects']:
                    upsert_object(doc, target)
                check(not doc['objects'][target].get('locked', False), f'Object {target!r} is locked')
                target_slot = doc['objects'][target]['slot']
            owners = _ensure_owners(doc) if target_slot != 0 else doc['owners']
            for lx, ty in select_cells(doc, selector):
                if grid[ty - 1][lx - 1] == 0:
                    continue
                cur_slot = owners[ty - 1][lx - 1] if owners is not None else 0
                if cur_slot != 0:
                    cur_oid = slot_map[cur_slot]
                    check(not doc['objects'][cur_oid].get('locked', False),
                          f'Object {cur_oid!r} is locked at cell {(ty - 1) * w + lx}')
                if owners is not None:
                    owners[ty - 1][lx - 1] = target_slot
            return active_obj

        case ['move', obj_id, dx_s, dy_s]:
            include_children = False
            oid = obj_id
            if obj_id.startswith('tree:'):
                oid = obj_id[5:]
                include_children = True
            elif obj_id.startswith('obj:'):
                oid = obj_id[4:]
            move_object(doc, oid, int(dx_s), int(dy_s), include_children=include_children)
            return active_obj

        case ['rect', left, top, across, down, shade]:
            lx, ty, rw, rh = map(int, (left, top, across, down))
            check_bounds(doc, lx, ty, rw, rh)
            idx = int(shade)
            for r in range(ty - 1, ty - 1 + rh):
                for c in range(lx - 1, lx - 1 + rw):
                    paint_cell(c, r, idx, active_obj)
            return active_obj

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
            check_bounds(doc, lx, ty, len(indices) if horizontal else 1, 1 if horizontal else len(indices))
            for offset, index in enumerate(indices):
                paint_cell(lx - 1 + (offset if horizontal else 0), ty - 1 + (0 if horizontal else offset), index, active_obj)
            return active_obj

        case _:
            raise ValueError(
                'Expected a stroke: colors, obj, px, fill, erase, replace, assign, move, rect, row, or col'
            )


def commit_mutation(
    canvas_path: Path | str,
    mutator,
    *,
    summary: str = 'edit',
    dry_run: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run an atomic mutation on a canvas, persist history & canvas if changed.

    Returns (result_dict, before_doc, after_doc).
    """
    path = Path(canvas_path)
    before = load_canvas(path)
    working = copy.deepcopy(before)

    mutator(working)
    _compact_owners(working)
    validate_canvas(working)

    diff = compute_diff(before, working)
    lock_changed = before['state']['locked'] != working['state']['locked']
    has_change = any((
        diff['index_changed'] > 0,
        diff['owner_changed'] > 0,
        diff['palette_changed'],
        diff['objects_changed'],
        diff['design_changed'],
        lock_changed,
    ))

    history = load_history(path, before['state']['rev'])
    result: dict[str, Any] = {
        'canvas': str(path),
        'width': working['width'],
        'height': working['height'],
        'locked': working['state']['locked'],
        'dry_run': dry_run,
        'committed': False,
        'rev': before['state']['rev'],
        'undo_depth': len(history),
        'index_changed': diff['index_changed'],
        'visual_changed': diff['visual_changed'],
        'shape_changed': diff['shape_changed'],
        'owner_changed': diff['owner_changed'],
        'palette_changed': diff['palette_changed'],
        'objects_changed': diff['objects_changed'],
        'design_changed': diff['design_changed'],
        'bbox': diff['bbox'],
        'touched_objects': diff['touched_objects'],
    }

    if dry_run or not has_change:
        return result, before, before

    history.append(_snapshot_of(before, summary=summary))
    new_rev = before['state']['rev'] + 1
    working['state']['rev'] = new_rev
    save_canvas(path, working)
    save_history(path, new_rev, history)

    result['committed'] = True
    result['rev'] = new_rev
    result['undo_depth'] = min(len(history), HISTORY_LIMIT)
    return result, before, working


def commit_strokes(
    canvas_path: Path | str,
    strokes: list[list[str]],
    *,
    default_obj: str | None = None,
    dry_run: bool = False,
    summary: str = '',
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    def _apply(doc: dict[str, Any]) -> None:
        active_obj = default_obj
        if active_obj is not None and active_obj != 'none' and active_obj not in doc['objects']:
            upsert_object(doc, active_obj)
        if active_obj == 'none':
            active_obj = None
        for line_no, tokens in enumerate(strokes, 1):
            if not tokens:
                continue
            try:
                active_obj = apply_stroke(doc, tokens, active_obj)
            except ValueError as error:
                raise ValueError(f'Line {line_no}: {error}') from error

    non_empty = sum(1 for s in strokes if s)
    return commit_mutation(
        canvas_path,
        _apply,
        summary=summary or f'paint({non_empty} ops)',
        dry_run=dry_run,
    )


def undo_canvas(canvas_path: Path | str, steps: int = 1) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    path = Path(canvas_path)
    before = load_canvas(path)
    history = load_history(path, before['state']['rev'])
    check(1 <= steps <= len(history), f'Available undo steps: {len(history)}')

    target_snap = history[-steps]
    remaining = history[:-steps]
    new_rev = before['state']['rev'] + 1
    after = _restore_snapshot(before, target_snap, new_rev=new_rev)

    save_canvas(path, after)
    save_history(path, new_rev, remaining)
    diff = compute_diff(before, after)

    result = {
        'canvas': str(path),
        'width': after['width'],
        'height': after['height'],
        'locked': after['state']['locked'],
        'steps_undone': steps,
        'committed': True,
        'rev': new_rev,
        'undo_depth': len(remaining),
        'index_changed': diff['index_changed'],
        'visual_changed': diff['visual_changed'],
        'shape_changed': diff['shape_changed'],
        'owner_changed': diff['owner_changed'],
        'palette_changed': diff['palette_changed'],
        'objects_changed': diff['objects_changed'],
        'design_changed': diff['design_changed'],
        'bbox': diff['bbox'],
        'touched_objects': diff['touched_objects'],
    }
    return result, before, after


def previous_snapshot_doc(canvas_path: Path | str, current: dict[str, Any]) -> dict[str, Any]:
    history = load_history(canvas_path, current['state']['rev'])
    check(bool(history), 'No previous undo snapshot available to compare against')
    return _restore_snapshot(current, history[-1], new_rev=history[-1]['rev'])
