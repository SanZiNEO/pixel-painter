"""PixelPad core: semantic canvases (pixelpad/2 flat, pixelpad/3 layered).

Single source of truth architecture:
- pixelpad/2: width, height, palette, grid, objects, owners, design, state
- pixelpad/3: width, height, palette, layers (ordered bottom -> top; each layer
  owns its grid and optional owners), objects, design, state. No top-level grid
  or owners are persisted in v3, so the composite is never a second authority.
- Derived data (composite, bbox, pixel counts, used colors, children):
    always computed dynamically, never redundantly stored.
- Working state (<dir>/_pixelpad/<stem>/history.json & previews):
    separated from formal canvas JSON; validated against state.rev.

All coordinates and global cell IDs are 1-based (top-left origin, row-major).
Palette index 0 is always "transparent"; indices 1..255 are opaque #RRGGBB.
Zero third-party dependencies (Pillow lives strictly in pixelpad_render.py).
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any


FORMAT_V2 = 'pixelpad/2'
FORMAT_V3 = 'pixelpad/3'
FORMAT = FORMAT_V3
SUPPORTED_FORMATS = (FORMAT_V2, FORMAT_V3)
HISTORY_FORMAT = FORMAT_V2  # legacy-compatible envelope; entries carry their own format
HISTORY_LIMIT = 20
MAX_SIDE = 128
DEFAULT_LAYER_ID = 'base'
LAYER_ACTION_WORDS = frozenset({'move', 'hide', 'show', 'lock', 'unlock', 'order'})
LAYER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
ARCHIVE_ENV = 'PIXELPAD_ARCHIVE_DIR'
WRITE_LOCK_TIMEOUT = 15.0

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


def validate_layer_id(layer_id: str) -> str:
    check(
        isinstance(layer_id, str) and bool(LAYER_ID_RE.fullmatch(layer_id))
        and layer_id not in LAYER_ACTION_WORDS and layer_id.lower() not in LAYER_ACTION_WORDS,
        f'Invalid layer ID {layer_id!r}. Use 1..32 chars [A-Za-z0-9_-] starting with letter/digit, '
        f'and avoid action words: {", ".join(sorted(LAYER_ACTION_WORDS))}.',
    )
    return layer_id


def is_layered(doc: dict[str, Any]) -> bool:
    return doc.get('format') == FORMAT_V3


def _active_layer_id(doc: dict[str, Any]) -> str:
    if not is_layered(doc):
        return DEFAULT_LAYER_ID
    candidate = doc.get('state', {}).get('active_layer')
    if isinstance(candidate, str) and _layer_by_id(doc, candidate) is not None:
        return candidate
    return doc['layers'][-1]['id']


def _empty_grid(width: int, height: int) -> list[list[int]]:
    return [[0] * width for _ in range(height)]


def _new_layer(layer_id: str, width: int, height: int) -> dict[str, Any]:
    return {
        'id': layer_id,
        'name': layer_id,
        'visible': True,
        'locked': False,
        'grid': _empty_grid(width, height),
        'owners': None,
    }


def _layer_by_id(doc: dict[str, Any], layer_id: str) -> dict[str, Any] | None:
    if not is_layered(doc):
        return None
    for layer in doc['layers']:
        if layer['id'] == layer_id:
            return layer
    return None


def _require_layer(doc: dict[str, Any], layer_id: str) -> dict[str, Any]:
    layer = _layer_by_id(doc, layer_id)
    check(layer is not None, f'Unknown layer {layer_id!r}. Available: {", ".join(l["id"] for l in doc["layers"])}')
    return layer


def _iter_layers(doc: dict[str, Any]):
    """Yield layer-like dicts (read-only view for v2 includes the implicit base layer)."""
    if is_layered(doc):
        yield from doc['layers']
    else:
        yield {
            'id': DEFAULT_LAYER_ID,
            'name': DEFAULT_LAYER_ID,
            'visible': True,
            'locked': False,
            'grid': doc['grid'],
            'owners': doc.get('owners'),
        }


def upgrade_to_v3(doc: dict[str, Any]) -> dict[str, Any]:
    """Convert an in-memory v2 document to pixelpad/3, keeping visible pixels/owners."""
    if is_layered(doc):
        return doc
    check(doc.get('format') == FORMAT_V2, f'Unsupported canvas format {doc.get("format")!r}')
    grid = doc.pop('grid')
    owners = doc.pop('owners', None)
    doc['layers'] = [{
        'id': DEFAULT_LAYER_ID,
        'name': DEFAULT_LAYER_ID,
        'visible': True,
        'locked': False,
        'grid': grid,
        'owners': owners,
    }]
    doc['format'] = FORMAT_V3
    doc.setdefault('state', {})['active_layer'] = DEFAULT_LAYER_ID
    return doc


def _composite_cells(doc: dict[str, Any]) -> tuple[list[list[int]], list[list[int]] | None]:
    width, height = doc['width'], doc['height']
    if not is_layered(doc):
        return doc['grid'], doc.get('owners')
    out_grid = _empty_grid(width, height)
    any_owners = any(layer.get('owners') is not None for layer in doc['layers'])
    out_owners = _empty_grid(width, height) if any_owners else None
    for layer in doc['layers']:
        if not layer.get('visible', True):
            continue
        lg = layer['grid']
        lo = layer.get('owners')
        for y0 in range(height):
            g_row = lg[y0]
            o_row = out_owners[y0] if out_owners is not None else None
            lo_row = lo[y0] if lo is not None else None
            out_row = out_grid[y0]
            for x0 in range(width):
                v = g_row[x0]
                if v != 0:
                    out_row[x0] = v
                    if out_owners is not None:
                        o_row[x0] = lo_row[x0] if lo_row is not None else 0
    if out_owners is not None and not any(v != 0 for row in out_owners for v in row):
        out_owners = None
    return out_grid, out_owners


def composite_grid(doc: dict[str, Any]) -> list[list[int]]:
    if not is_layered(doc):
        return doc['grid']
    return _composite_cells(doc)[0]


def composite_owners(doc: dict[str, Any]) -> list[list[int]] | None:
    if not is_layered(doc):
        return doc.get('owners')
    return _composite_cells(doc)[1]


def layer_summaries(canvas: dict[str, Any] | str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Return short JSON-serializable layer descriptions from bottom to top."""
    doc = canvas if isinstance(canvas, dict) else load_canvas(canvas)
    out: list[dict[str, Any]] = []
    for idx, layer in enumerate(_iter_layers(doc)):
        grid = layer['grid']
        px = sum(1 for row in grid for v in row if v != 0)
        out.append({
            'id': layer['id'],
            'name': layer.get('name', layer['id']),
            'visible': bool(layer.get('visible', True)),
            'locked': bool(layer.get('locked', False)),
            'index': idx,
            'pixel_count': px,
        })
    return out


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
    layered: bool = False,
) -> dict[str, Any]:
    width, height = parse_size(size)
    check(stage in VALID_STAGES, f'Invalid stage {stage!r}; choose from {", ".join(VALID_STAGES)}')
    palette: list[str] = ['transparent']
    if palette_spec:
        set_colors(palette, palette_spec)
    design = default_design()
    design['goal'] = goal.strip()
    design['stage'] = stage
    if layered:
        return {
            'format': FORMAT_V3,
            'width': width,
            'height': height,
            'palette': palette,
            'layers': [_new_layer(DEFAULT_LAYER_ID, width, height)],
            'objects': {},
            'design': design,
            'state': {'rev': 0, 'locked': False, 'active_layer': DEFAULT_LAYER_ID},
        }
    return {
        'format': FORMAT_V2,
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


def _validate_grid_shape(grid: Any, width: int, height: int, palette_len: int, label: str) -> None:
    check(
        isinstance(grid, list) and len(grid) == height
        and all(isinstance(row, list) and len(row) == width for row in grid),
        f'{label} size mismatch',
    )
    check(
        all(type(v) is int and 0 <= v < palette_len for row in grid for v in row),
        f'Unknown palette index in {label.lower()}',
    )


def _validate_owners_grid(owners: Any, grid: list[list[int]], width: int, height: int, slots: set[int], label: str) -> None:
    if owners is None:
        return
    check(
        isinstance(owners, list) and len(owners) == height
        and all(isinstance(row, list) and len(row) == width for row in owners),
        f'{label} size mismatch',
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


def validate_canvas(doc: dict[str, Any]) -> None:
    check(isinstance(doc, dict), 'Canvas JSON must be an object')
    fmt = doc.get('format')
    check(
        fmt in SUPPORTED_FORMATS,
        f"Unsupported canvas format {fmt!r} (expected {' or '.join(repr(f) for f in SUPPORTED_FORMATS)}). "
        "Create a new canvas with 'create'.",
    )
    width, height = doc.get('width'), doc.get('height')
    validate_dimensions(width, height)

    palette = doc.get('palette')
    check(isinstance(palette, list) and 1 <= len(palette) <= 256, 'Invalid palette size')
    check(palette[0] == 'transparent', 'Palette index 0 must be "transparent"')
    for idx in range(1, len(palette)):
        normalize_color(palette[idx])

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

    if fmt == FORMAT_V2:
        grid = doc.get('grid')
        _validate_grid_shape(grid, width, height, len(palette), 'Grid')
        _validate_owners_grid(doc.get('owners'), grid, width, height, slots, 'Owners grid')
    else:
        check('grid' not in doc and 'owners' not in doc,
              'pixelpad/3 stores pixels and owners inside layers; remove top-level grid/owners')
        layers = doc.get('layers')
        check(isinstance(layers, list) and len(layers) >= 1, 'Canvas must keep at least one layer')
        seen_layer_ids: set[str] = set()
        for layer in layers:
            check(isinstance(layer, dict), 'Each layer must be an object')
            layer_id = layer.get('id')
            validate_layer_id(layer_id)
            check(layer_id not in seen_layer_ids, f'Duplicate layer ID {layer_id!r}')
            seen_layer_ids.add(layer_id)
            if 'name' in layer:
                check(isinstance(layer['name'], str), f'Layer {layer_id!r} name must be a string')
            check(isinstance(layer.get('visible', True), bool), f'Invalid visible flag on layer {layer_id!r}')
            check(isinstance(layer.get('locked', False), bool), f'Invalid locked flag on layer {layer_id!r}')
            grid = layer.get('grid')
            _validate_grid_shape(grid, width, height, len(palette), f'Layer {layer_id!r} grid')
            _validate_owners_grid(layer.get('owners'), grid, width, height, slots, f'Layer {layer_id!r} owners')
        state_obj = doc.get('state')
        if isinstance(state_obj, dict) and 'active_layer' in state_obj:
            active = state_obj['active_layer']
            check(isinstance(active, str) and active in seen_layer_ids,
                  f'state.active_layer must name an existing layer, got {active!r}')

    design = doc.get('design')
    check(isinstance(design, dict), 'design must be an object')
    stage = design.get('stage', 'foundation')
    check(stage in VALID_STAGES, f'Invalid design.stage {stage!r}')

    state = doc.get('state')
    check(isinstance(state, dict), 'state must be an object')
    check(type(state.get('rev')) is int and state['rev'] >= 0, 'state.rev must be a non-negative integer')
    check(isinstance(state.get('locked'), bool), 'state.locked must be a boolean')


def _compact_owners(doc: dict[str, Any]) -> None:
    if is_layered(doc):
        for layer in doc['layers']:
            owners = layer.get('owners')
            if owners is not None and not any(v != 0 for row in owners for v in row):
                layer['owners'] = None
        return
    owners = doc.get('owners')
    if owners is None:
        return
    if not any(v != 0 for row in owners for v in row):
        doc['owners'] = None


def _ensure_layer_owners(layer: dict[str, Any], width: int, height: int) -> list[list[int]]:
    if layer.get('owners') is None:
        layer['owners'] = [[0] * width for _ in range(height)]
    return layer['owners']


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


def _atomic_write_bytes(target: Path, data: bytes, *, create: bool = False) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if create:
        with target.open('xb') as stream:
            stream.write(data)
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def canvas_write_lock(canvas_path: Path | str, *, timeout: float = WRITE_LOCK_TIMEOUT):
    """Cross-process inter-process mutex for one canvas (advisory, released on crash)."""
    path = Path(canvas_path)
    lock_dir = work_dir_for(path)
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / 'write.lock'
    handle = open(lock_path, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b'\x00')
                handle.flush()
            deadline = time.monotonic() + timeout
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise ValueError(f'Canvas is busy (write lock timeout after {timeout:.0f}s): {path}')
                    time.sleep(0.02)
            try:
                yield
            finally:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def canvas_archive_key(canvas_path: Path | str) -> str:
    path = Path(canvas_path)
    normalized = os.path.normcase(str(path.resolve()))
    digest = hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:12]
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', path.stem) or 'canvas'
    return f'{stem}-{digest}'


def _archive_root() -> Path | None:
    raw = os.environ.get(ARCHIVE_ENV, '').strip()
    return Path(raw).expanduser() if raw else None


def _stage_archive_record(
    canvas_path: Path,
    doc: dict[str, Any],
    *,
    summary: str,
    previous_rev: int | None,
    archive_root: Path,
) -> tuple[Path, Path]:
    """Write one immutable archive record into a staging dir; finalize later via os.replace."""
    key = canvas_archive_key(canvas_path)
    root = archive_root / key
    root.mkdir(parents=True, exist_ok=True)
    rev = doc['state']['rev']
    stamp = time.strftime('%Y%m%dT%H%M%S', time.gmtime())
    stem = f'rev_{rev:06d}_{stamp}_{os.getpid()}_{uuid.uuid4().hex[:8]}'
    final_dir = root / stem
    stage_dir = root / f'.staging_{stem}'
    stage_dir.mkdir(parents=False, exist_ok=False)
    try:
        snapshot = json.dumps(doc, ensure_ascii=False, separators=(',', ':')) + '\n'
        (stage_dir / 'snapshot.json').write_text(snapshot, encoding='utf-8')
        meta: dict[str, Any] = {
            'canvas': str(canvas_path.resolve()),
            'canvas_key': key,
            'rev': rev,
            'previous_rev': previous_rev,
            'summary': summary,
            'format': doc['format'],
            'layers': [layer['id'] for layer in doc['layers']] if is_layered(doc) else [DEFAULT_LAYER_ID],
            'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'preview': None,
        }
        try:
            import pixelpad_render as _render

            image = _render.render_image(doc, mode='native')
            (stage_dir / 'preview.png').write_bytes(_render.image_to_png_bytes(image))
            meta['preview'] = 'preview.png'
        except Exception as error:  # snapshot JSON still reproduces the original image
            meta['preview_error'] = str(error)
        (stage_dir / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        return stage_dir, final_dir
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise


def _persist_commit(
    canvas_path: Path | str,
    after: dict[str, Any],
    history_entries: list[dict[str, Any]],
    *,
    summary: str,
    previous_rev: int | None,
) -> str | None:
    """Persist canvas + undo sidecar + optional archive as one rollback-capable transaction."""
    path = Path(canvas_path)
    hpath = history_path_for(path)
    before_bytes = path.read_bytes() if path.is_file() else None
    before_history = hpath.read_bytes() if hpath.is_file() else None
    archive_root = _archive_root()
    staged: Path | None = None
    final_dir: Path | None = None
    if archive_root is not None:
        try:
            staged, final_dir = _stage_archive_record(
                path, after, summary=summary, previous_rev=previous_rev, archive_root=archive_root
            )
        except Exception as exc:
            raise OSError(f'Archive write failed under {archive_root}: {exc}') from exc
    try:
        save_canvas(path, after)
        try:
            save_history(path, after['state']['rev'], history_entries)
        except Exception as exc:
            raise OSError(f'History write failed under {hpath.parent}: {exc}') from exc
        if staged is not None and final_dir is not None:
            try:
                os.replace(staged, final_dir)
            except Exception as exc:
                raise OSError(f'Archive finalize failed under {archive_root}: {exc}') from exc
        return str(final_dir) if final_dir is not None else None
    except Exception:
        try:
            if before_bytes is not None:
                _atomic_write_bytes(path, before_bytes)
            if before_history is not None:
                _atomic_write_bytes(hpath, before_history)
            elif hpath.is_file():
                hpath.unlink(missing_ok=True)
        except Exception:
            pass
        if staged is not None:
            shutil.rmtree(staged, ignore_errors=True)
        if final_dir is not None:
            shutil.rmtree(final_dir, ignore_errors=True)
        raise


def save_canvas(path: Path | str, doc: dict[str, Any], *, create: bool = False) -> None:
    target = Path(path)
    check(target.suffix.lower() == '.json', 'Canvas path must end with .json')
    _compact_owners(doc)
    validate_canvas(doc)
    data = (json.dumps(doc, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    _atomic_write_bytes(target, data, create=create)


def _snapshot_of(doc: dict[str, Any], summary: str = '') -> dict[str, Any]:
    snap: dict[str, Any] = {
        'format': doc['format'],
        'rev': doc['state']['rev'],
        'locked': doc['state']['locked'],
        'active_layer': doc['state'].get('active_layer'),
        'palette': list(doc['palette']),
        'objects': copy.deepcopy(doc['objects']),
        'design': copy.deepcopy(doc['design']),
        'summary': summary,
    }
    if is_layered(doc):
        snap['layers'] = copy.deepcopy(doc['layers'])
    else:
        snap['grid'] = [row.copy() for row in doc['grid']]
        snap['owners'] = [row.copy() for row in doc['owners']] if doc['owners'] is not None else None
    return snap


def _restore_snapshot(doc: dict[str, Any], snap: dict[str, Any], new_rev: int) -> dict[str, Any]:
    fmt = snap.get('format') or (FORMAT_V2 if 'grid' in snap else FORMAT_V3)
    check(fmt in SUPPORTED_FORMATS, f'Unsupported snapshot format {fmt!r}')
    restored: dict[str, Any] = {
        'format': fmt,
        'width': doc['width'],
        'height': doc['height'],
        'palette': list(snap['palette']),
        'objects': copy.deepcopy(snap['objects']),
        'design': copy.deepcopy(snap['design']),
        'state': {'rev': new_rev, 'locked': bool(snap['locked'])},
    }
    if fmt == FORMAT_V3:
        restored['layers'] = copy.deepcopy(snap.get('layers') or [])
        if isinstance(snap.get('active_layer'), str) and any(l['id'] == snap['active_layer'] for l in restored['layers']):
            restored['state']['active_layer'] = snap['active_layer']
    else:
        restored['grid'] = [row.copy() for row in snap['grid']]
        restored['owners'] = [row.copy() for row in snap['owners']] if snap.get('owners') is not None else None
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
    if payload.get('format') not in SUPPORTED_FORMATS or payload.get('head_rev') != expected_rev:
        return []
    entries = payload.get('entries')
    return entries if isinstance(entries, list) else []


def save_history(canvas_path: Path | str, head_rev: int, entries: list[dict[str, Any]]) -> None:
    hpath = history_path_for(canvas_path)
    payload = {
        'format': HISTORY_FORMAT,
        'head_rev': head_rev,
        'entries': entries[-HISTORY_LIMIT:],
    }
    data = (json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    _atomic_write_bytes(hpath, data)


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
    if is_layered(doc) and isinstance(doc['state'].get('active_layer'), str) and _layer_by_id(doc, doc['state']['active_layer']) is not None:
        cloned['state']['active_layer'] = doc['state']['active_layer']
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


def select_cells(
    doc: dict[str, Any],
    selector: str,
    layer: dict[str, Any] | None = None,
) -> list[tuple[int, int]]:
    """Resolve cell IDs or semantic selector to sorted 1-based (x, y) coords.

    With `layer`, selectors apply to that layer only (the active layer in a
    layered canvas). Without it, v2 uses its grid; v3 uses the visible composite.
    """
    w, h = doc['width'], doc['height']
    if layer is not None:
        grid = layer['grid']
        owners = layer.get('owners')
    elif is_layered(doc):
        grid, owners = _composite_cells(doc)
    else:
        grid = doc['grid']
        owners = doc.get('owners')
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
    slot_map = _slot_to_id(doc)

    direct_coords: dict[str, list[tuple[int, int]]] = {oid: [] for oid in doc['objects']}
    direct_colors: dict[str, set[int]] = {oid: set() for oid in doc['objects']}
    children: dict[str, list[str]] = {oid: [] for oid in doc['objects']}

    for oid, meta in doc['objects'].items():
        parent = meta.get('parent')
        if parent in children:
            children[parent].append(oid)

    for layer in _iter_layers(doc):
        owners = layer.get('owners')
        if owners is None:
            continue
        grid = layer['grid']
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


def _layers_signature(doc: dict[str, Any]) -> dict[str, Any]:
    if is_layered(doc):
        return {
            'format': doc['format'],
            'active_layer': _active_layer_id(doc),
            'layers': [
                {
                    'id': layer['id'],
                    'name': layer.get('name', layer['id']),
                    'visible': bool(layer.get('visible', True)),
                    'locked': bool(layer.get('locked', False)),
                    'grid': layer['grid'],
                    'owners': layer.get('owners'),
                }
                for layer in doc['layers']
            ],
        }
    return {
        'format': doc.get('format'),
        'layers': [{
            'id': DEFAULT_LAYER_ID,
            'name': DEFAULT_LAYER_ID,
            'visible': True,
            'locked': False,
            'grid': doc['grid'],
            'owners': doc.get('owners'),
        }],
    }


def compute_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    check(
        before['width'] == after['width'] and before['height'] == after['height'],
        f"Canvas sizes differ: {before['width']}x{before['height']} vs {after['width']}x{after['height']}",
    )
    w, h = after['width'], after['height']
    b_pal = before['palette']
    a_pal = after['palette']
    b_grid, b_own = _composite_cells(before)
    a_grid, a_own = _composite_cells(after)
    b_s2i = _slot_to_id(before)
    a_s2i = _slot_to_id(after)

    index_changed = 0
    shape_changed = 0
    owner_changed = 0
    visual_cells: list[tuple[int, int]] = []
    visual_ids: list[int] = []
    touched_objects: set[str] = set()

    for y0 in range(h):
        b_row = b_grid[y0]
        a_row = a_grid[y0]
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

    # Per-layer owner changes (including hidden layers) for touched_objects.
    b_layers = {layer['id']: layer for layer in _iter_layers(before)}
    a_layers = {layer['id']: layer for layer in _iter_layers(after)}
    for lid in set(b_layers) | set(a_layers):
        bl = b_layers.get(lid)
        al = a_layers.get(lid)
        b_o = bl.get('owners') if bl is not None else None
        a_o = al.get('owners') if al is not None else None
        if b_o is None and a_o is None:
            continue
        for y0 in range(h):
            b_row = b_o[y0] if b_o is not None else None
            a_row = a_o[y0] if a_o is not None else None
            for x0 in range(w):
                bo = b_s2i.get(b_row[x0], '') if b_row is not None else ''
                ao = a_s2i.get(a_row[x0], '') if a_row is not None else ''
                if bo != ao:
                    if bo:
                        touched_objects.add(bo)
                    if ao:
                        touched_objects.add(ao)

    bbox: tuple[int, int, int, int] | None = None
    if visual_cells:
        xs = [c[0] for c in visual_cells]
        ys = [c[1] for c in visual_cells]
        bbox = (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

    layers_changed = (
        before.get('format') != after.get('format')
        or _layers_signature(before) != _layers_signature(after)
    )
    return {
        'index_changed': index_changed,
        'visual_changed': len(visual_cells),
        'shape_changed': shape_changed,
        'owner_changed': owner_changed,
        'layers_changed': layers_changed,
        'palette_changed': before['palette'] != after['palette'],
        'objects_changed': before['objects'] != after['objects'],
        'design_changed': before['design'] != after['design'],
        'bbox': bbox,
        'changed_ids': visual_ids,
        'touched_objects': sorted(touched_objects),
    }


def canvas_status(doc: dict[str, Any], undo_depth: int = 0) -> dict[str, Any]:
    w, h = doc['width'], doc['height']
    grid, owners = _composite_cells(doc)
    counts = Counter(v for row in grid for v in row)
    opaque = w * h - counts[0]
    unassigned = sum(
        1
        for y0 in range(h)
        for x0 in range(w)
        if grid[y0][x0] != 0 and (owners is None or owners[y0][x0] == 0)
    )
    palette_rows = [{'i': idx, 'v': val, 'count': counts[idx]} for idx, val in enumerate(doc['palette'])]
    return {
        'format': doc['format'],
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
        'layers': layer_summaries(doc),
        'active_layer': _active_layer_id(doc),
    }


def query_cells(doc: dict[str, Any], spec: str) -> list[dict[str, Any]]:
    w, h = doc['width'], doc['height']
    grid, owners = _composite_cells(doc)
    slot_map = _slot_to_id(doc)
    out = []
    for cell_id in select_ids(spec, w * h):
        y0, x0 = divmod(cell_id - 1, w)
        idx = grid[y0][x0]
        owner_slot = owners[y0][x0] if owners is not None else 0
        row: dict[str, Any] = {
            'id': cell_id,
            'x': x0 + 1,
            'y': y0 + 1,
            'index': idx,
            'color': doc['palette'][idx],
            'obj': slot_map.get(owner_slot),
        }
        if is_layered(doc):
            top_layer = None
            for layer in reversed(doc['layers']):
                if layer.get('visible', True) and layer['grid'][y0][x0] != 0:
                    top_layer = layer['id']
                    break
            row['layer'] = top_layer
        out.append(row)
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

    targets: list[tuple[list[list[int]], list[list[int]], list[tuple[int, int]]]] = []
    for layer in _iter_layers(doc):
        owners = layer.get('owners')
        if owners is None:
            continue
        owned = [(x0, y0) for y0 in range(doc['height']) for x0 in range(doc['width']) if owners[y0][x0] == slot]
        if not owned:
            continue
        if layer.get('locked', False):
            raise ValueError(f'Layer {layer["id"]!r} is locked; cannot change object {obj_id!r} ownership')
        target_grid = doc['grid'] if not is_layered(doc) else layer['grid']
        target_owners = doc['owners'] if not is_layered(doc) else owners
        targets.append((target_grid, target_owners, owned))

    # Re-parent direct children to this object's parent so hierarchy stays intact.
    for other_id, other_meta in doc['objects'].items():
        if other_meta.get('parent') == obj_id:
            other_meta['parent'] = parent
    for target_grid, target_owners, owned in targets:
        for x0, y0 in owned:
            target_owners[y0][x0] = 0
            if erase_pixels:
                target_grid[y0][x0] = 0
    del doc['objects'][obj_id]
    _compact_owners(doc)


def _move_flat_object(doc: dict[str, Any], obj_id: str, ids: list[str], dx: int, dy: int) -> int:
    owners = doc.get('owners')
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
    for x0, y0, _, _ in cells:
        nx, ny = x0 + dx, y0 + dy
        check(0 <= nx < w and 0 <= ny < h,
              f'Move ({dx},{dy}) pushes object {obj_id!r} cell ({x0 + 1},{y0 + 1}) outside {w}x{h}')
        dest_slot = owners[ny][nx]
        if dest_slot != 0 and dest_slot not in moving_slots:
            dest_oid = slot_map[dest_slot]
            check(not doc['objects'][dest_oid].get('locked', False),
                  f'Move collides with locked object {dest_oid!r} at ({nx + 1},{ny + 1})')
    for x0, y0, _, _ in cells:
        grid[y0][x0] = 0
        owners[y0][x0] = 0
    for x0, y0, col_idx, slot in cells:
        grid[y0 + dy][x0 + dx] = col_idx
        owners[y0 + dy][x0 + dx] = slot if col_idx != 0 else 0
    return len(cells)


def move_object(
    doc: dict[str, Any],
    obj_id: str,
    dx: int,
    dy: int,
    *,
    include_children: bool = False,
    layer_ids: list[str] | None = None,
) -> int:
    check(not doc['state']['locked'], 'Canvas shape is locked; cannot move object')
    ids = _descendant_ids(doc, obj_id) if include_children or doc['objects'].get(obj_id, {}).get('kind') == 'group' else [obj_id]
    for oid in ids:
        check(oid in doc['objects'], f'Unknown object {oid!r}')
        check(not doc['objects'][oid].get('locked', False), f'Object {oid!r} is locked')

    if dx == 0 and dy == 0:
        return 0
    if not is_layered(doc):
        return _move_flat_object(doc, obj_id, ids, dx, dy)

    moving_slots = {doc['objects'][oid]['slot'] for oid in ids}
    slot_map = _slot_to_id(doc)
    w, h = doc['width'], doc['height']
    if layer_ids is None:
        target_layers = list(doc['layers'])
    else:
        target_layers = [_require_layer(doc, lid) for lid in layer_ids]

    plans: list[tuple[dict[str, Any], list[tuple[int, int, int, int]], int]] = []
    for layer in target_layers:
        owners = layer.get('owners')
        if owners is None:
            continue
        cells: list[tuple[int, int, int, int]] = []
        for y0 in range(h):
            for x0 in range(w):
                if owners[y0][x0] in moving_slots:
                    cells.append((x0, y0, layer['grid'][y0][x0], owners[y0][x0]))
        if not cells:
            continue
        check(not layer.get('locked', False), f'Layer {layer["id"]!r} is locked')
        for x0, y0, _, _ in cells:
            nx, ny = x0 + dx, y0 + dy
            check(0 <= nx < w and 0 <= ny < h,
                  f'Move ({dx},{dy}) pushes object {obj_id!r} cell ({x0 + 1},{y0 + 1}) outside {w}x{h}')
            dest_slot = owners[ny][nx]
            if dest_slot != 0 and dest_slot not in moving_slots:
                dest_oid = slot_map[dest_slot]
                check(not doc['objects'][dest_oid].get('locked', False),
                      f'Move collides with locked object {dest_oid!r} at ({nx + 1},{ny + 1})')
        plans.append((layer, cells, 0))

    total = 0
    for layer, cells, _ in plans:
        grid = layer['grid']
        owners = layer['owners']
        for x0, y0, _, _ in cells:
            grid[y0][x0] = 0
            owners[y0][x0] = 0
        for x0, y0, col_idx, slot in cells:
            grid[y0 + dy][x0 + dx] = col_idx
            owners[y0 + dy][x0 + dx] = slot if col_idx != 0 else 0
        total += len(cells)
    return total


def switch_or_create_layer(doc: dict[str, Any], layer_id: str) -> str:
    validate_layer_id(layer_id)
    if not is_layered(doc):
        if layer_id == DEFAULT_LAYER_ID:
            return DEFAULT_LAYER_ID
        upgrade_to_v3(doc)
    layer = _layer_by_id(doc, layer_id)
    if layer is None:
        layer = _new_layer(layer_id, doc['width'], doc['height'])
        doc['layers'].append(layer)
    doc.setdefault('state', {})['active_layer'] = layer_id
    return layer_id


def move_layer(doc: dict[str, Any], layer_id: str, dx: int, dy: int) -> int:
    if not is_layered(doc):
        check(layer_id == DEFAULT_LAYER_ID, f'Unknown layer {layer_id!r}')
        if dx == 0 and dy == 0:
            return 0
        upgrade_to_v3(doc)
    layer = _require_layer(doc, layer_id)
    check(not doc['state']['locked'], 'Canvas shape is locked; cannot move layer')
    check(not layer.get('locked', False), f'Layer {layer_id!r} is locked')
    if dx == 0 and dy == 0:
        return 0
    w, h = doc['width'], doc['height']
    grid = layer['grid']
    owners = layer.get('owners')
    slot_map = _slot_to_id(doc)
    cells: list[tuple[int, int, int, int]] = []
    for y0 in range(h):
        for x0 in range(w):
            cur_idx = grid[y0][x0]
            cur_slot = owners[y0][x0] if owners is not None else 0
            if cur_idx != 0 or cur_slot != 0:
                cells.append((x0, y0, cur_idx, cur_slot))
    if not cells:
        return 0
    for x0, y0, _, cur_slot in cells:
        if cur_slot != 0:
            oid = slot_map[cur_slot]
            check(not doc['objects'][oid].get('locked', False), f'Object {oid!r} is locked; cannot move layer {layer_id!r}')
        nx, ny = x0 + dx, y0 + dy
        check(0 <= nx < w and 0 <= ny < h,
              f'Layer move ({dx},{dy}) pushes layer {layer_id!r} cell ({x0 + 1},{y0 + 1}) outside {w}x{h}')
    new_grid = _empty_grid(w, h)
    new_owners = _empty_grid(w, h) if owners is not None else None
    for x0, y0, cur_idx, cur_slot in cells:
        new_grid[y0 + dy][x0 + dx] = cur_idx
        if new_owners is not None:
            new_owners[y0 + dy][x0 + dx] = cur_slot
    layer['grid'] = new_grid
    layer['owners'] = new_owners
    return len(cells)


def order_layer(doc: dict[str, Any], layer_id: str, index: int) -> int:
    if not is_layered(doc):
        check(layer_id == DEFAULT_LAYER_ID, f'Unknown layer {layer_id!r}')
        check(index == 0, f'Layer index {index} out of range 0..0')
        return 0
    layer = _require_layer(doc, layer_id)
    check(not layer.get('locked', False), f'Layer {layer_id!r} is locked')
    layers = doc['layers']
    check(0 <= index < len(layers), f'Layer index {index} out of range 0..{len(layers) - 1}')
    current = layers.index(layer)
    if current == index:
        return current
    layers.pop(current)
    layers.insert(index, layer)
    return index


def set_layer_visible(doc: dict[str, Any], layer_id: str, visible: bool) -> None:
    if not is_layered(doc):
        check(layer_id == DEFAULT_LAYER_ID, f'Unknown layer {layer_id!r}')
        if visible:
            return
        upgrade_to_v3(doc)
    layer = _require_layer(doc, layer_id)
    layer['visible'] = bool(visible)


def set_layer_locked(doc: dict[str, Any], layer_id: str, locked: bool) -> None:
    if not is_layered(doc):
        check(layer_id == DEFAULT_LAYER_ID, f'Unknown layer {layer_id!r}')
        if not locked:
            return
        upgrade_to_v3(doc)
    layer = _require_layer(doc, layer_id)
    layer['locked'] = bool(locked)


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


def _layer_view_for_stroke(doc: dict[str, Any], active_layer_id: str | None):
    if is_layered(doc):
        lid = active_layer_id if active_layer_id is not None else _active_layer_id(doc)
        layer = _layer_by_id(doc, lid)
        check(layer is not None, f'Unknown layer {lid!r}')
        return layer, False, lid
    lid = active_layer_id or DEFAULT_LAYER_ID
    check(
        lid == DEFAULT_LAYER_ID,
        f'Unknown layer {lid!r} on a single-layer canvas; run layer {lid} first to create it',
    )
    virtual = {
        'id': DEFAULT_LAYER_ID,
        'name': DEFAULT_LAYER_ID,
        'visible': True,
        'locked': False,
        'grid': doc['grid'],
        'owners': doc.get('owners'),
    }
    return virtual, True, DEFAULT_LAYER_ID


def _sync_layer_view(doc: dict[str, Any], layer: dict[str, Any], virtual: bool) -> None:
    if virtual:
        doc['owners'] = layer['owners'] if layer['owners'] is not None else None


def _composite_index_at(doc: dict[str, Any], x0: int, y0: int) -> int:
    if not is_layered(doc):
        return doc['grid'][y0][x0]
    for layer in reversed(doc['layers']):
        if not layer.get('visible', True):
            continue
        value = layer['grid'][y0][x0]
        if value != 0:
            return value
    return 0


def _composite_index_after_change(doc: dict[str, Any], target_layer: dict[str, Any], x0: int, y0: int, new_idx: int) -> int:
    for layer in reversed(doc['layers']):
        if not layer.get('visible', True):
            continue
        value = new_idx if layer is target_layer else layer['grid'][y0][x0]
        if value != 0:
            return value
    return 0


def _apply_stroke_state(
    doc: dict[str, Any],
    words: list[str],
    active_obj: str | None,
    active_layer: str | None,
) -> tuple[str | None, str | None]:
    """Apply one unified stroke to doc in-place. Returns (active_obj, active_layer)."""
    w = doc['width']
    slot_map = _slot_to_id(doc)

    def get_layer():
        layer, virtual, lid = _layer_view_for_stroke(doc, active_layer)
        return layer, virtual, lid

    def paint_cell(layer: dict[str, Any], virtual: bool, x0: int, y0: int, index: int, target_obj: str | None) -> None:
        check(0 <= index < len(doc['palette']), f'Unknown palette index {index}')
        check(not layer.get('locked', False), f'Layer {layer["id"]!r} is locked')
        if doc['state']['locked']:
            if is_layered(doc):
                before = _composite_index_at(doc, x0, y0)
                after = _composite_index_after_change(doc, layer, x0, y0, index)
            else:
                before = layer['grid'][y0][x0]
                after = index
            if bool(before) != bool(after):
                raise ValueError(f'Shape locked: cell {y0 * w + x0 + 1} cannot change opacity')

        owners = layer.get('owners')
        cur_slot = owners[y0][x0] if owners is not None else 0
        if cur_slot != 0:
            cur_oid = slot_map.get(cur_slot)
            if cur_oid is None:
                slot_map.update(_slot_to_id(doc))
                cur_oid = slot_map[cur_slot]
            if doc['objects'][cur_oid].get('locked', False):
                raise ValueError(f'Object {cur_oid!r} is locked at cell {y0 * w + x0 + 1}')

        if target_obj is not None:
            check(target_obj in doc['objects'], f'Unknown object {target_obj!r}')
            if doc['objects'][target_obj].get('locked', False):
                raise ValueError(f'Object {target_obj!r} is locked')

        layer['grid'][y0][x0] = index
        if index == 0:
            if owners is not None:
                owners[y0][x0] = 0
        elif target_obj is not None:
            owners = _ensure_layer_owners(layer, w, doc['height'])
            owners[y0][x0] = doc['objects'][target_obj]['slot']
        _sync_layer_view(doc, layer, virtual)

    match words:
        case ['colors', *rest] if rest:
            set_colors(doc['palette'], ' '.join(rest))
            return active_obj, active_layer

        case ['obj', target, *kv]:
            if target == 'none':
                check(not kv, 'obj none takes no attributes')
                return None, active_layer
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
            return target, active_layer

        case ['layer']:
            raise ValueError('Usage: layer <id> | layer move|hide|show|lock|unlock|order ...')

        case ['layer', *rest] if rest:
            action = rest[0]
            if action in LAYER_ACTION_WORDS:
                check(len(rest) >= 2, f'Layer action {action!r} requires a layer ID')
                lid = rest[1]
                validate_layer_id(lid)
                if action == 'move':
                    check(len(rest) == 4, 'Usage: layer move <id> <dx> <dy>')
                    move_layer(doc, lid, int(rest[2]), int(rest[3]))
                elif action in ('hide', 'show'):
                    check(len(rest) == 2, f'Usage: layer {action} <id>')
                    set_layer_visible(doc, lid, action == 'show')
                elif action in ('lock', 'unlock'):
                    check(len(rest) == 2, f'Usage: layer {action} <id>')
                    set_layer_locked(doc, lid, action == 'lock')
                elif action == 'order':
                    check(len(rest) == 3, 'Usage: layer order <id> <index>')
                    order_layer(doc, lid, int(rest[2]))
                return active_obj, active_layer
            check(len(rest) == 1, 'Usage: layer <id> | layer move|hide|show|lock|unlock|order ...')
            active_layer = switch_or_create_layer(doc, rest[0])
            return active_obj, active_layer

        case ['px', left, top, shade]:
            lx, ty = int(left), int(top)
            check_bounds(doc, lx, ty, 1, 1)
            layer, virtual, _ = get_layer()
            paint_cell(layer, virtual, lx - 1, ty - 1, int(shade), active_obj)
            return active_obj, active_layer

        case ['fill', selector, shade]:
            idx = int(shade)
            layer, virtual, _ = get_layer()
            for lx, ty in select_cells(doc, selector, layer):
                paint_cell(layer, virtual, lx - 1, ty - 1, idx, active_obj)
            return active_obj, active_layer

        case ['erase', selector]:
            layer, virtual, _ = get_layer()
            for lx, ty in select_cells(doc, selector, layer):
                paint_cell(layer, virtual, lx - 1, ty - 1, 0, None)
            return active_obj, active_layer

        case ['replace', selector, from_shade, to_shade]:
            src_idx, dst_idx = int(from_shade), int(to_shade)
            check(0 <= src_idx < len(doc['palette']), f'Unknown palette index {src_idx}')
            check(0 <= dst_idx < len(doc['palette']), f'Unknown palette index {dst_idx}')
            layer, virtual, _ = get_layer()
            if selector.strip() == 'all':
                coords = [(x0 + 1, y0 + 1) for y0 in range(doc['height']) for x0 in range(w)]
            else:
                coords = select_cells(doc, selector, layer)
            for lx, ty in coords:
                if layer['grid'][ty - 1][lx - 1] == src_idx:
                    paint_cell(layer, virtual, lx - 1, ty - 1, dst_idx, active_obj)
            return active_obj, active_layer

        case ['assign', selector, target]:
            layer, virtual, _ = get_layer()
            check(not layer.get('locked', False), f'Layer {layer["id"]!r} is locked')
            if target == 'none':
                target_slot = 0
            else:
                if target not in doc['objects']:
                    upsert_object(doc, target)
                check(not doc['objects'][target].get('locked', False), f'Object {target!r} is locked')
                target_slot = doc['objects'][target]['slot']
            owners = _ensure_layer_owners(layer, w, doc['height']) if target_slot != 0 else layer.get('owners')
            for lx, ty in select_cells(doc, selector, layer):
                if layer['grid'][ty - 1][lx - 1] == 0:
                    continue
                cur_slot = owners[ty - 1][lx - 1] if owners is not None else 0
                if cur_slot != 0:
                    cur_oid = slot_map.get(cur_slot)
                    if cur_oid is None:
                        cur_oid = _slot_to_id(doc)[cur_slot]
                    check(not doc['objects'][cur_oid].get('locked', False),
                          f'Object {cur_oid!r} is locked at cell {(ty - 1) * w + lx}')
                if owners is not None:
                    owners[ty - 1][lx - 1] = target_slot
            if virtual:
                doc['owners'] = owners if owners is not None else None
            return active_obj, active_layer

        case ['move', obj_id, dx_s, dy_s]:
            include_children = False
            oid = obj_id
            if obj_id.startswith('tree:'):
                oid = obj_id[5:]
                include_children = True
            elif obj_id.startswith('obj:'):
                oid = obj_id[4:]
            move_object(doc, oid, int(dx_s), int(dy_s), include_children=include_children)
            return active_obj, active_layer

        case ['rect', left, top, across, down, shade]:
            lx, ty, rw, rh = map(int, (left, top, across, down))
            check_bounds(doc, lx, ty, rw, rh)
            idx = int(shade)
            layer, virtual, _ = get_layer()
            for r in range(ty - 1, ty - 1 + rh):
                for c in range(lx - 1, lx - 1 + rw):
                    paint_cell(layer, virtual, c, r, idx, active_obj)
            return active_obj, active_layer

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
            layer, virtual, _ = get_layer()
            for offset, index in enumerate(indices):
                paint_cell(
                    layer, virtual,
                    lx - 1 + (offset if horizontal else 0),
                    ty - 1 + (0 if horizontal else offset),
                    index, active_obj,
                )
            return active_obj, active_layer

        case _:
            raise ValueError(
                'Expected a stroke: colors, obj, layer, px, fill, erase, replace, assign, move, rect, row, or col'
            )


def apply_stroke(doc: dict[str, Any], words: list[str], active_obj: str | None) -> str | None:
    """Backward-compatible single-stroke wrapper; prefer commit_strokes for layer state."""
    active_obj, _ = _apply_stroke_state(doc, words, active_obj, None)
    return active_obj


def _check_expected_rev(doc: dict[str, Any], expected_rev: int | None) -> None:
    if expected_rev is None:
        return
    check(not isinstance(expected_rev, bool), f'Invalid expected_rev {expected_rev!r}; expected a non-negative integer')
    try:
        wanted = int(expected_rev)
    except (TypeError, ValueError) as error:
        raise ValueError(f'Invalid expected_rev {expected_rev!r}; expected a non-negative integer') from error
    if wanted < 0:
        raise ValueError(f'Invalid expected_rev {expected_rev!r}; expected a non-negative integer')
    if doc['state']['rev'] != wanted:
        raise ValueError(
            f'Stale revision: expected r{wanted}, current r{doc["state"]["rev"]}. '
            'Reload the canvas and retry.'
        )


def commit_mutation(
    canvas_path: Path | str,
    mutator,
    *,
    summary: str = 'edit',
    dry_run: bool = False,
    expected_rev: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run an atomic mutation on a canvas, persist history, archive & canvas if changed.

    Returns (result_dict, before_doc, after_doc). All writers serialize on a
    per-canvas cross-process lock; optional expected_rev rejects stale writers.
    """
    path = Path(canvas_path)
    with canvas_write_lock(path):
        before = load_canvas(path)
        _check_expected_rev(before, expected_rev)
        working = copy.deepcopy(before)

        mutator(working)
        _compact_owners(working)
        validate_canvas(working)

        diff = compute_diff(before, working)
        lock_changed = before['state']['locked'] != working['state']['locked']
        has_change = any((
            diff['index_changed'] > 0,
            diff['owner_changed'] > 0,
            diff['layers_changed'],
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
            'layers_changed': diff['layers_changed'],
            'palette_changed': diff['palette_changed'],
            'objects_changed': diff['objects_changed'],
            'design_changed': diff['design_changed'],
            'bbox': diff['bbox'],
            'touched_objects': diff['touched_objects'],
            'archive_path': None,
        }

        if dry_run or not has_change:
            return result, before, before

        history.append(_snapshot_of(before, summary=summary))
        new_rev = before['state']['rev'] + 1
        working['state']['rev'] = new_rev
        archive_path = _persist_commit(
            path,
            working,
            history,
            summary=summary,
            previous_rev=before['state']['rev'],
        )

        result['committed'] = True
        result['rev'] = new_rev
        result['undo_depth'] = min(len(history), HISTORY_LIMIT)
        result['archive_path'] = archive_path
        return result, before, working


def commit_strokes(
    canvas_path: Path | str,
    strokes: list[list[str]],
    *,
    default_obj: str | None = None,
    dry_run: bool = False,
    summary: str = '',
    expected_rev: int | None = None,
    default_layer: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    def _apply(doc: dict[str, Any]) -> None:
        active_obj = default_obj
        if active_obj is not None and active_obj != 'none' and active_obj not in doc['objects']:
            upsert_object(doc, active_obj)
        if active_obj == 'none':
            active_obj = None
        active_layer = switch_or_create_layer(doc, default_layer) if default_layer is not None else None
        for line_no, tokens in enumerate(strokes, 1):
            if not tokens:
                continue
            try:
                active_obj, active_layer = _apply_stroke_state(doc, tokens, active_obj, active_layer)
            except ValueError as error:
                raise ValueError(f'Line {line_no}: {error}') from error

    non_empty = sum(1 for s in strokes if s)
    return commit_mutation(
        canvas_path,
        _apply,
        summary=summary or f'paint({non_empty} ops)',
        dry_run=dry_run,
        expected_rev=expected_rev,
    )


def undo_canvas(
    canvas_path: Path | str,
    steps: int = 1,
    *,
    expected_rev: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    path = Path(canvas_path)
    with canvas_write_lock(path):
        before = load_canvas(path)
        _check_expected_rev(before, expected_rev)
        history = load_history(path, before['state']['rev'])
        check(1 <= steps <= len(history), f'Available undo steps: {len(history)}')

        target_snap = history[-steps]
        remaining = history[:-steps]
        new_rev = before['state']['rev'] + 1
        after = _restore_snapshot(before, target_snap, new_rev=new_rev)
        archive_path = _persist_commit(
            path,
            after,
            remaining,
            summary=f'undo {steps} step(s)',
            previous_rev=before['state']['rev'],
        )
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
            'layers_changed': diff['layers_changed'],
            'palette_changed': diff['palette_changed'],
            'objects_changed': diff['objects_changed'],
            'design_changed': diff['design_changed'],
            'bbox': diff['bbox'],
            'touched_objects': diff['touched_objects'],
            'archive_path': archive_path,
        }
        return result, before, after


def previous_snapshot_doc(canvas_path: Path | str, current: dict[str, Any]) -> dict[str, Any]:
    history = load_history(canvas_path, current['state']['rev'])
    check(bool(history), 'No previous undo snapshot available to compare against')
    return _restore_snapshot(current, history[-1], new_rev=history[-1]['rev'])
