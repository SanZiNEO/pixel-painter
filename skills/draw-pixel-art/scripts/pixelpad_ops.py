"""Structured JSON op adapter for the PixelPad stdio MCP server.

Validates JSON op batches strictly and lowers them to pixelpad_core stroke
token lists. Tokens are passed directly to the core — never shell commands
and never unvalidated user strings. Layer commands follow pixelpad_core:

    layer <id>                    select (auto-creates at top when missing)
    layer move <id> <dx> <dy>
    layer order <id> <index>
    layer hide|show|lock|unlock <id>

Lowering is pure: it never touches files. The MCP handler loads the canvas
once, passes the document here for exact bounds/palette validation, and hands
the lowered token list to pixelpad_core.commit_strokes as one atomic edit.
"""

from __future__ import annotations

import re
from typing import Any

import pixelpad_core as core

LAYER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
PALETTE_KEY_RE = re.compile(r'^[1-9][0-9]{0,2}$')
MAX_TEXT = 2000
MAX_Z = 100000

SELECTOR_KEYS = ('cells', 'rect', 'obj', 'tree', 'color', 'all', 'unassigned')
LAYER_MANAGE = {
    'layer_move': 'move',
    'layer_order': 'order',
    'layer_hide': 'hide',
    'layer_show': 'show',
    'layer_lock': 'lock',
    'layer_unlock': 'unlock',
}
OP_NAMES = (
    'layer', 'layer_move', 'layer_order', 'layer_hide', 'layer_show', 'layer_lock',
    'layer_unlock', 'colors', 'obj', 'obj_none', 'px', 'row', 'col', 'rect', 'fill',
    'erase', 'replace', 'assign', 'move',
)


def core_supports_layers() -> bool:
    """True when the shared core implements layer strokes and layer_summaries.

    Probes an in-memory 4x4 canvas only; never writes files.
    """
    summaries = getattr(core, 'layer_summaries', None)
    apply = getattr(core, 'apply_stroke', None)
    create = getattr(core, 'create_canvas', None)
    if not (callable(summaries) and callable(apply) and callable(create)):
        return False
    try:
        try:
            probe = create('4x4', layered=True)
        except TypeError:
            probe = create('4x4')
        apply(probe, ['layer', 'probe'], None)
        listed = summaries(probe)
        if not isinstance(listed, list) or not any(item.get('id') == 'probe' for item in listed if isinstance(item, dict)):
            return False
        apply(probe, ['layer', 'hide', 'probe'], None)
        listed = summaries(probe)
        return any(item.get('id') == 'probe' and item.get('visible') is False for item in listed if isinstance(item, dict))
    except Exception:
        return False


def layers_text(doc: dict[str, Any]) -> str | None:
    """Compact bottom-to-top layer summary, or None when the core is not layered."""
    fn = getattr(core, 'layer_summaries', None)
    if not callable(fn):
        return None
    layers = fn(doc)
    core.check(isinstance(layers, list), 'core.layer_summaries must return a list')
    if not layers:
        return '-'
    parts: list[str] = []
    for item in layers:
        core.check(isinstance(item, dict) and isinstance(item.get('id'), str), 'invalid layer summary from core')
        flags: list[str] = []
        if item.get('visible') is False:
            flags.append('hidden')
        if item.get('locked') is True:
            flags.append('locked')
        parts.append(item['id'] + (f"({','.join(flags)})" if flags else ''))
    return ', '.join(parts)


def _int(value: Any, where: str, field: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    core.check(type(value) is int, f'{where}: {field} must be an integer')
    if minimum is not None:
        core.check(value >= minimum, f'{where}: {field} must be >= {minimum}')
    if maximum is not None:
        core.check(value <= maximum, f'{where}: {field} must be <= {maximum}')
    return value


def _req(op: dict[str, Any], key: str, where: str) -> Any:
    core.check(key in op, f'{where}: missing required field {key!r}')
    return op[key]


def _reject_unknown(op: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(op) - allowed)
    core.check(not unknown, f'{where}: unknown field(s): {", ".join(unknown)}')


def _text(value: Any, where: str, field: str) -> str:
    core.check(isinstance(value, str), f'{where}: {field} must be a string')
    core.check(len(value) <= MAX_TEXT, f'{where}: {field} must be <= {MAX_TEXT} characters')
    core.check(
        not any(ord(ch) < 32 or ord(ch) == 127 for ch in value),
        f'{where}: {field} must not contain control characters',
    )
    return value


def _layer_id(value: Any, where: str, field: str = 'layer') -> str:
    validator = getattr(core, 'validate_layer_id', None)
    if callable(validator):
        try:
            return validator(value)
        except ValueError as error:
            raise ValueError(f'{where}: {field}: {error}') from error
    core.check(
        isinstance(value, str) and bool(LAYER_ID_RE.fullmatch(value)),
        f'{where}: {field} must be 1..32 chars [A-Za-z0-9_-] starting with a letter or digit',
    )
    return value


def _obj_id(value: Any, where: str, field: str = 'id') -> str:
    try:
        return core.validate_obj_id(value)
    except ValueError as error:
        raise ValueError(f'{where}: {field}: {error}') from error


def _index(value: Any, palette_len: int, where: str, field: str = 'index') -> int:
    idx = _int(value, where, field, minimum=0, maximum=255)
    core.check(idx < palette_len, f'{where}: {field} {idx} is outside palette 0..{palette_len - 1}')
    return idx


def _lower_colors(op: dict[str, Any], palette_len: int, where: str) -> tuple[list[str], int]:
    _reject_unknown(op, {'op', 'values'}, where)
    values = _req(op, 'values', where)
    core.check(
        isinstance(values, dict) and bool(values),
        f'{where}: values must be a non-empty object mapping palette index to #RRGGBB',
    )
    parsed: list[tuple[int, str]] = []
    for key, raw in values.items():
        core.check(
            isinstance(key, str) and bool(PALETTE_KEY_RE.fullmatch(key)),
            f'{where}: invalid palette index key {key!r}',
        )
        idx = int(key)
        core.check(1 <= idx <= 255, f'{where}: palette index must be 1..255')
        try:
            color = core.normalize_color(raw)
        except ValueError as error:
            raise ValueError(f'{where}: palette index {idx}: {error}') from error
        parsed.append((idx, color))
    parsed.sort(key=lambda item: item[0])
    next_len = palette_len
    for idx, _color in parsed:
        core.check(
            idx <= next_len,
            f'{where}: palette entries must be consecutive (next: {next_len}, got: {idx})',
        )
        if idx == next_len:
            next_len += 1
    spec = ';'.join(f'{idx}={color}' for idx, color in parsed)
    return ['colors', spec], next_len


def _lower_selector(selector: Any, doc: dict[str, Any], palette_len: int, where: str) -> str:
    core.check(
        isinstance(selector, dict),
        f'{where}: selector must be an object with exactly one of {", ".join(SELECTOR_KEYS)}',
    )
    try:
        _reject_unknown(selector, set(SELECTOR_KEYS), where)
    except ValueError as error:
        raise ValueError(f'{error} (selector keys: {", ".join(SELECTOR_KEYS)})') from error
    keys = [key for key in SELECTOR_KEYS if key in selector]
    core.check(len(keys) == 1, f'{where}: selector must contain exactly one of {", ".join(SELECTOR_KEYS)}')
    key = keys[0]
    value = selector[key]
    width, height = doc['width'], doc['height']
    limit = width * height

    if key == 'cells':
        core.check(isinstance(value, list) and bool(value), f'{where}: selector.cells must be a non-empty array of cell IDs')
        core.check(len(value) <= limit, f'{where}: selector.cells cannot exceed {limit} entries')
        for i, raw in enumerate(value):
            _int(raw, where, f'selector.cells[{i}]', minimum=1, maximum=limit)
        return ','.join(str(raw) for raw in value)

    if key == 'rect':
        core.check(isinstance(value, list) and len(value) == 4, f'{where}: selector.rect must be [x, y, w, h]')
        lx, ty, rw, rh = (
            _int(raw, where, f'selector.rect[{i}]', minimum=1) for i, raw in enumerate(value)
        )
        core.check(
            lx + rw - 1 <= width and ty + rh - 1 <= height,
            f'{where}: selector.rect {value!r} is outside {width}x{height}',
        )
        rows: list[str] = []
        for y0 in range(ty, ty + rh):
            start = (y0 - 1) * width + lx
            end = start + rw - 1
            rows.append(str(start) if start == end else f'{start}~{end}')
        return ','.join(rows)

    if key in ('obj', 'tree'):
        return f'{key}:{_obj_id(value, where, f"selector.{key}")}'

    if key == 'color':
        idx = _index(value, palette_len, where, 'selector.color')
        return f'color:{idx}'

    if key == 'unassigned':
        core.check(value is True, f'{where}: selector.unassigned must be true')
        return 'unassigned'

    core.check(value is True, f'{where}: selector.all must be true')
    return 'all'


def _lower_line(op: dict[str, Any], doc: dict[str, Any], palette_len: int, where: str) -> list[str]:
    horizontal = op['op'] == 'row'
    _reject_unknown(op, {'op', 'x', 'y', 'indices', 'runs', 'layer'}, where)
    x = _int(_req(op, 'x', where), where, 'x', minimum=1, maximum=doc['width'])
    y = _int(_req(op, 'y', where), where, 'y', minimum=1, maximum=doc['height'])
    has_indices, has_runs = 'indices' in op, 'runs' in op
    core.check(has_indices != has_runs, f'{where}: provide exactly one of indices or runs')

    indices: list[int] = []
    if has_indices:
        raw_indices = op['indices']
        core.check(isinstance(raw_indices, list) and bool(raw_indices), f'{where}: indices must be a non-empty array')
        for i, raw in enumerate(raw_indices):
            indices.append(_index(raw, palette_len, where, f'indices[{i}]'))
    else:
        raw_runs = op['runs']
        core.check(isinstance(raw_runs, list) and bool(raw_runs), f'{where}: runs must be a non-empty array')
        for i, run in enumerate(raw_runs):
            rwhere = f'{where}.runs[{i}]'
            core.check(isinstance(run, dict), f'{rwhere}: run must be an object')
            _reject_unknown(run, {'index', 'count'}, rwhere)
            idx = _index(_req(run, 'index', rwhere), palette_len, rwhere, 'index')
            count = _int(_req(run, 'count', rwhere), rwhere, 'count', minimum=1, maximum=core.MAX_SIDE)
            indices.extend([idx] * count)
            core.check(len(indices) <= core.MAX_SIDE, f'{where}: run length exceeds {core.MAX_SIDE}')

    core.check(bool(indices), f'{where}: empty run')
    if horizontal:
        core.check(
            x + len(indices) - 1 <= doc['width'],
            f'{where}: row of {len(indices)} cells from x={x} exceeds width {doc["width"]}',
        )
        return ['row', str(y), str(x), *[str(i) for i in indices]]
    core.check(
        y + len(indices) - 1 <= doc['height'],
        f'{where}: column of {len(indices)} cells from y={y} exceeds height {doc["height"]}',
    )
    return ['col', str(x), str(y), *[str(i) for i in indices]]


def _lower_obj(op: dict[str, Any], where: str) -> list[str]:
    _reject_unknown(op, {'op', 'id', 'layer', 'name', 'parent', 'kind', 'role', 'z', 'notes'}, where)
    oid = _obj_id(_req(op, 'id', where), where, 'id')
    tokens = ['obj', oid]
    for key in ('name', 'role', 'notes'):
        if key in op:
            tokens.append(f'{key}={_text(op[key], where, key)}')
    if 'parent' in op:
        parent = op['parent']
        tokens.append('parent=none' if parent is None else f'parent={_obj_id(parent, where, "parent")}')
    if 'kind' in op:
        kind = op['kind']
        core.check(
            isinstance(kind, str) and kind in core.VALID_KINDS,
            f'{where}: kind must be one of {", ".join(core.VALID_KINDS)}',
        )
        tokens.append(f'kind={kind}')
    if 'z' in op:
        z = op['z']
        tokens.append('z=none' if z is None else f'z={_int(z, where, "z", minimum=-MAX_Z, maximum=MAX_Z)}')
    return tokens


def _target_layer(op: dict[str, Any], group_layer: str | None, where: str) -> str | None:
    if 'layer' not in op:
        return group_layer
    lid = _layer_id(op['layer'], where, 'layer')
    core.check(
        group_layer is None or group_layer == lid,
        f'{where}: layer {lid!r} contradicts group layer {group_layer!r}',
    )
    return lid


def _layer_op_id(op: dict[str, Any], group_layer: str | None, selected: str | None, where: str) -> str:
    explicit: str | None = None
    if 'id' in op:
        explicit = _layer_id(op['id'], where, 'id')
        if 'layer' in op:
            other = _layer_id(op['layer'], where, 'layer')
            core.check(other == explicit, f'{where}: conflicting layer ids {explicit!r} and {other!r}')
    elif 'layer' in op:
        explicit = _layer_id(op['layer'], where, 'layer')
    if group_layer is not None:
        if explicit is not None:
            core.check(group_layer == explicit, f'{where}: layer {explicit!r} contradicts group layer {group_layer!r}')
        return group_layer
    if explicit is not None:
        return explicit
    core.check(selected is not None, f'{where}: {op["op"]} needs an explicit layer id or an active selected layer')
    return selected


def lower_ops(ops: Any, *, doc: dict[str, Any]) -> list[list[str]]:
    """Validate and lower a structured JSON op batch to core stroke tokens."""
    core.check(
        isinstance(doc, dict) and 'palette' in doc and 'width' in doc and 'height' in doc,
        'lower_ops requires a loaded canvas document',
    )
    core.check(isinstance(ops, list) and bool(ops), 'ops must be a non-empty array of operation objects')
    palette_len = len(doc['palette'])
    out: list[list[str]] = []
    selected: str | None = None

    def select_layer(lid: str | None) -> None:
        nonlocal selected
        if lid is not None and selected != lid:
            out.append(['layer', lid])
            selected = lid

    def lower_one(op: Any, group_layer: str | None, where: str) -> None:
        nonlocal selected, palette_len
        core.check(isinstance(op, dict), f'{where}: op must be an object')
        core.check('ops' not in op, f'{where}: nested layer groups are not allowed')
        name = _req(op, 'op', where)
        core.check(
            isinstance(name, str) and name in OP_NAMES,
            f'{where}: unknown op {name!r}; expected one of {", ".join(OP_NAMES)}',
        )

        if name == 'layer':
            _reject_unknown(op, {'op', 'id'}, where)
            lid = _layer_id(_req(op, 'id', where), where, 'id')
            core.check(
                group_layer is None or group_layer == lid,
                f'{where}: layer {lid!r} contradicts group layer {group_layer!r}',
            )
            out.append(['layer', lid])
            selected = lid
            return

        if name in LAYER_MANAGE:
            sub = LAYER_MANAGE[name]
            if sub == 'move':
                _reject_unknown(op, {'op', 'id', 'layer', 'dx', 'dy'}, where)
            elif sub == 'order':
                _reject_unknown(op, {'op', 'id', 'layer', 'index'}, where)
            else:
                _reject_unknown(op, {'op', 'id', 'layer'}, where)
            lid = _layer_op_id(op, group_layer, selected, where)
            if sub == 'move':
                bound = core.MAX_SIDE - 1
                dx = _int(_req(op, 'dx', where), where, 'dx', minimum=-bound, maximum=bound)
                dy = _int(_req(op, 'dy', where), where, 'dy', minimum=-bound, maximum=bound)
                core.check(dx != 0 or dy != 0, f'{where}: layer_move requires non-zero dx or dy')
                out.append(['layer', 'move', lid, str(dx), str(dy)])
            elif sub == 'order':
                index = _int(_req(op, 'index', where), where, 'index', minimum=0, maximum=255)
                out.append(['layer', 'order', lid, str(index)])
            else:
                out.append(['layer', sub, lid])
            selected = None
            return

        if name == 'colors':
            tokens, palette_len = _lower_colors(op, palette_len, where)
            out.append(tokens)
            return

        layer = _target_layer(op, group_layer, where)

        if name == 'obj':
            tokens = _lower_obj(op, where)
            select_layer(layer)
            out.append(tokens)
            return

        if name == 'obj_none':
            _reject_unknown(op, {'op', 'layer'}, where)
            select_layer(layer)
            out.append(['obj', 'none'])
            return

        if name == 'px':
            _reject_unknown(op, {'op', 'layer', 'x', 'y', 'index'}, where)
            x = _int(_req(op, 'x', where), where, 'x', minimum=1, maximum=doc['width'])
            y = _int(_req(op, 'y', where), where, 'y', minimum=1, maximum=doc['height'])
            idx = _index(_req(op, 'index', where), palette_len, where)
            select_layer(layer)
            out.append(['px', str(x), str(y), str(idx)])
            return

        if name in ('row', 'col'):
            tokens = _lower_line(op, doc, palette_len, where)
            select_layer(layer)
            out.append(tokens)
            return

        if name == 'rect':
            _reject_unknown(op, {'op', 'layer', 'x', 'y', 'w', 'h', 'index'}, where)
            x = _int(_req(op, 'x', where), where, 'x', minimum=1, maximum=doc['width'])
            y = _int(_req(op, 'y', where), where, 'y', minimum=1, maximum=doc['height'])
            w = _int(_req(op, 'w', where), where, 'w', minimum=1, maximum=doc['width'])
            h = _int(_req(op, 'h', where), where, 'h', minimum=1, maximum=doc['height'])
            core.check(
                x + w - 1 <= doc['width'] and y + h - 1 <= doc['height'],
                f'{where}: rect ({x},{y},{w},{h}) is outside {doc["width"]}x{doc["height"]}',
            )
            idx = _index(_req(op, 'index', where), palette_len, where)
            select_layer(layer)
            out.append(['rect', str(x), str(y), str(w), str(h), str(idx)])
            return

        if name == 'fill':
            _reject_unknown(op, {'op', 'layer', 'selector', 'index'}, where)
            selector = _lower_selector(_req(op, 'selector', where), doc, palette_len, where)
            idx = _index(_req(op, 'index', where), palette_len, where)
            select_layer(layer)
            out.append(['fill', selector, str(idx)])
            return

        if name == 'erase':
            _reject_unknown(op, {'op', 'layer', 'selector'}, where)
            selector = _lower_selector(_req(op, 'selector', where), doc, palette_len, where)
            select_layer(layer)
            out.append(['erase', selector])
            return

        if name == 'replace':
            _reject_unknown(op, {'op', 'layer', 'selector', 'from', 'to'}, where)
            selector = _lower_selector(_req(op, 'selector', where), doc, palette_len, where)
            src = _index(_req(op, 'from', where), palette_len, where, 'from')
            dst = _index(_req(op, 'to', where), palette_len, where, 'to')
            select_layer(layer)
            out.append(['replace', selector, str(src), str(dst)])
            return

        if name == 'assign':
            _reject_unknown(op, {'op', 'layer', 'selector', 'id'}, where)
            selector = _lower_selector(_req(op, 'selector', where), doc, palette_len, where)
            raw_target = _req(op, 'id', where)
            target = 'none' if raw_target == 'none' else _obj_id(raw_target, where, 'id')
            select_layer(layer)
            out.append(['assign', selector, target])
            return

        # move
        _reject_unknown(op, {'op', 'layer', 'id', 'tree', 'dx', 'dy'}, where)
        oid = _obj_id(_req(op, 'id', where), where, 'id')
        tree = op.get('tree', False)
        core.check(isinstance(tree, bool), f'{where}: tree must be a boolean')
        bound = core.MAX_SIDE - 1
        dx = _int(_req(op, 'dx', where), where, 'dx', minimum=-bound, maximum=bound)
        dy = _int(_req(op, 'dy', where), where, 'dy', minimum=-bound, maximum=bound)
        core.check(dx != 0 or dy != 0, f'{where}: move requires non-zero dx or dy')
        select_layer(layer)
        out.append(['move', f'tree:{oid}' if tree else oid, str(dx), str(dy)])

    for index, item in enumerate(ops):
        where = f'ops[{index}]'
        core.check(isinstance(item, dict), f'{where}: op must be an object')
        if 'ops' in item:
            _reject_unknown(item, {'layer', 'ops'}, where)
            group_layer = _layer_id(_req(item, 'layer', where), where, 'layer')
            inner = _req(item, 'ops', where)
            core.check(isinstance(inner, list) and bool(inner), f'{where}: group ops must be a non-empty array')
            select_layer(group_layer)
            for j, sub in enumerate(inner):
                lower_one(sub, group_layer, f'{where}.ops[{j}]')
        else:
            lower_one(item, None, where)

    return out
