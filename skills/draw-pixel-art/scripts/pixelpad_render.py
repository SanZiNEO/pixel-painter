"""PixelPad v2 rendering, visual inspection views, semantic overlays, and auto-previews.

Pillow (10.1+) is imported lazily inside rendering functions so pure-JSON
workflows work cleanly without Pillow installed.

Strict guarantees:
- Pure transparent checkerboard NEVER tints or modifies opaque subject pixels.
- Numbers, grids, and semantic color overlays NEVER enter formal artwork exports.
- Preview failure or --no-preview actively clears stale preview files so old
  images can never masquerade as the current canvas revision.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pixelpad_core as core


MAX_RENDER_SIDE = 4096
LARGE_NUMBERED_CELL_LIMIT = 1024  # > 32x32 requires --region / --obj or explicit --full

CHECKER_LIGHT = (244, 244, 244)
CHECKER_DARK = (224, 224, 224)

# Distinct categorical palette for semantic overlay inspection (never written to artwork)
SEMANTIC_SWATCHES: tuple[tuple[int, int, int], ...] = (
    (226, 78, 66),
    (52, 152, 219),
    (46, 184, 114),
    (243, 156, 18),
    (155, 89, 182),
    (26, 188, 156),
    (230, 126, 34),
    (232, 67, 147),
    (99, 110, 250),
    (139, 195, 74),
    (0, 188, 212),
    (121, 85, 72),
)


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

    r, g, b = map(linear, rgb)
    brightness = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return (255, 255, 255) if brightness < 0.179 else (0, 0, 0)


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


def _palette_rgba(doc: dict[str, Any]) -> list[tuple[int, int, int, int]]:
    return [(0, 0, 0, 0)] + [(*core.parse_rgb(v), 255) for v in doc['palette'][1:]]


def _render_numbered_image(
    doc: dict[str, Any],
    region: tuple[int, int, int, int],
    colors: list[tuple[int, int, int, int]],
    background: tuple[int, int, int] | None,
    grid: list[list[int]] | None = None,
):
    from PIL import Image, ImageDraw, ImageFont

    if grid is None:
        grid = core.composite_grid(doc)
    left, top, width, height = region
    digits = len(str(doc['width'] * doc['height']))
    cell_size = 40 if digits <= 4 else 48
    font = ImageFont.load_default(size=16 if digits <= 3 else 13)
    image = Image.new('RGB', (width * cell_size, height * cell_size))
    draw = ImageDraw.Draw(image)

    for row in range(height):
        for column in range(width):
            src_r, src_c = top - 1 + row, left - 1 + column
            idx = grid[src_r][src_c]
            blank = CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK
            rgb = colors[idx][:3] if idx else (background or blank)
            ink = ink_for(rgb)
            line = tuple((7 * shade + mark) // 8 for shade, mark in zip(rgb, ink))
            sx, sy = column * cell_size, row * cell_size
            draw.rectangle((sx, sy, sx + cell_size - 1, sy + cell_size - 1), fill=rgb)
            draw.line([(sx, sy + cell_size - 1), (sx, sy), (sx + cell_size - 1, sy)], fill=line)
            label = str(src_r * doc['width'] + src_c + 1)
            draw.text((sx + cell_size // 2, sy + cell_size // 2), label, font=font, anchor='mm', fill=ink)
    return image


def _render_checker_image(
    doc: dict[str, Any],
    region: tuple[int, int, int, int],
    colors: list[tuple[int, int, int, int]],
    scale: int,
    *,
    inner_mode: str = 'checker',
    grid: list[list[int]] | None = None,
):
    """Gray/white checkerboard strictly behind transparent (index 0) cells.

    Opaque cells retain their exact, untouched palette RGB values.
    """
    from PIL import Image, ImageOps

    if grid is None:
        grid = core.composite_grid(doc)
    left, top, width, height = region
    rgb_pixels: list[tuple[int, int, int]] = []
    for r in range(height):
        src_r = top - 1 + r
        g_row = grid[src_r]
        for c in range(width):
            src_c = left - 1 + c
            idx = g_row[src_c]
            if idx == 0:
                rgb_pixels.append(CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK)
            elif inner_mode == 'silhouette':
                rgb_pixels.append((0, 0, 0))
            else:
                rgb_pixels.append(colors[idx][:3])

    image = Image.new('RGB', (width, height))
    image.putdata(rgb_pixels)
    if inner_mode == 'gray':
        gray_data = list(ImageOps.grayscale(image).convert('RGB').getdata())
        merged = []
        pos = 0
        for r in range(height):
            src_r = top - 1 + r
            g_row = grid[src_r]
            for c in range(width):
                src_c = left - 1 + c
                if g_row[src_c] == 0:
                    merged.append(CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK)
                else:
                    merged.append(gray_data[pos])
                pos += 1
        image.putdata(merged)
    if scale > 1:
        image = image.resize((width * scale, height * scale), Image.Resampling.NEAREST)
    return image


def _apply_grid_overlay(image, width: int, height: int, scale: int):
    from PIL import Image, ImageDraw

    if scale < 4:
        return image
    out = image.convert('RGBA')
    overlay = Image.new('RGBA', out.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line_rgba = (128, 128, 128, 96)
    for c in range(1, width):
        x = c * scale
        draw.line([(x, 0), (x, height * scale - 1)], fill=line_rgba)
    for r in range(1, height):
        y = r * scale
        draw.line([(0, y), (width * scale - 1, y)], fill=line_rgba)
    return Image.alpha_composite(out, overlay)


def _render_semantic_image(doc: dict[str, Any], region: tuple[int, int, int, int], scale: int):
    """Render an inspection map showing semantic object ownership & legend."""
    from PIL import Image, ImageDraw

    left, top, width, height = region
    eff_scale = scale if scale > 1 else smart_work_scale(width, height)
    core.check(1 <= eff_scale <= 64 and eff_scale * max(width, height) <= MAX_RENDER_SIDE,
               f'Invalid scale: max {MAX_RENDER_SIDE} px per side')

    ordered_ids = sorted(doc['objects'].keys())
    slot_color: dict[int, tuple[int, int, int]] = {}
    id_color: dict[str, tuple[int, int, int]] = {}
    for idx, oid in enumerate(ordered_ids):
        col = SEMANTIC_SWATCHES[idx % len(SEMANTIC_SWATCHES)]
        slot_color[doc['objects'][oid]['slot']] = col
        id_color[oid] = col

    unassigned_color = (150, 156, 165)
    grid = core.composite_grid(doc)
    owners = core.composite_owners(doc)
    pixels: list[tuple[int, int, int]] = []
    for r in range(height):
        src_r = top - 1 + r
        for c in range(width):
            src_c = left - 1 + c
            if grid[src_r][src_c] == 0:
                pixels.append(CHECKER_LIGHT if (src_r + src_c) % 2 == 0 else CHECKER_DARK)
            else:
                slot = owners[src_r][src_c] if owners is not None else 0
                pixels.append(slot_color.get(slot, unassigned_color))

    map_img = Image.new('RGB', (width, height))
    map_img.putdata(pixels)
    if eff_scale > 1:
        map_img = map_img.resize((width * eff_scale, height * eff_scale), Image.Resampling.NEAREST)

    # Legend sidebar
    stats = core.derive_object_stats(doc)
    legend_rows: list[tuple[tuple[int, int, int], str]] = []
    for oid in ordered_ids:
        st = stats[oid]
        if st['pixel_count'] == 0:
            continue
        suffix = f" ({st['pixel_count']}px)"
        if st['locked']:
            suffix += ' [L]'
        legend_rows.append((id_color[oid], f"{oid}: {st['name']}{suffix}"))
    unassigned_count = sum(
        1 for y0 in range(doc['height']) for x0 in range(doc['width'])
        if grid[y0][x0] != 0 and (owners is None or owners[y0][x0] == 0)
    )
    if unassigned_count > 0:
        legend_rows.append((unassigned_color, f'unassigned ({unassigned_count}px)'))

    pad = 12
    legend_w = 240 if legend_rows else 0
    row_h = 22
    panel_w = map_img.width + pad * 2 + (legend_w + pad if legend_w else 0)
    panel_h = max(map_img.height + pad * 2, len(legend_rows) * row_h + pad * 2 + 24)
    panel = Image.new('RGB', (panel_w, panel_h), (246, 247, 249))
    draw = ImageDraw.Draw(panel)
    font = _load_font(12)

    panel.paste(map_img, (pad, pad))
    draw.rectangle((pad - 1, pad - 1, pad + map_img.width, pad + map_img.height), outline=(205, 210, 216))

    if legend_rows:
        lx = pad * 2 + map_img.width
        ly = pad
        draw.text((lx, ly), 'Semantic Map (inspection only)', fill=(35, 40, 48), font=font)
        ly += 22
        for col, text in legend_rows:
            draw.rectangle((lx, ly + 2, lx + 12, ly + 14), fill=col, outline=(90, 95, 102))
            draw.text((lx + 18, ly), text[:34], fill=(40, 45, 52), font=font)
            ly += row_h
    return panel


def render_image(
    doc: dict[str, Any],
    *,
    mode: str = 'clean',
    background: str | None = None,
    scale: int | None = None,
    region: tuple[int, int, int, int] | None = None,
    tile: int = 1,
    tile_seam: bool = False,
    allow_large_numbered: bool = False,
):
    from PIL import Image, ImageDraw, ImageOps

    region = region or (1, 1, doc['width'], doc['height'])
    core.check_bounds(doc, *region)
    left, top, width, height = region
    core.check(1 <= tile <= 5, 'Tile repeat must be 1..5')

    colors = _palette_rgba(doc)
    bg_rgb = core.parse_rgb(background) if background else None
    grid = core.composite_grid(doc)

    if mode == 'numbered':
        core.check(scale is None or scale == 1, 'Numbered cells are sized automatically; omit --scale')
        core.check(tile == 1, '--tile cannot be combined with numbered mode')
        if width * height > LARGE_NUMBERED_CELL_LIMIT and not allow_large_numbered:
            raise ValueError(
                f'Numbered region has {width * height} cells (>{LARGE_NUMBERED_CELL_LIMIT}). '
                'Pass --obj <id> or --region X Y W H for a focused crop, or --full for the entire canvas.'
            )
        return _render_numbered_image(doc, region, colors, bg_rgb, grid=grid)

    if mode == 'semantic':
        core.check(tile == 1, '--tile cannot be combined with semantic mode')
        return _render_semantic_image(doc, region, scale or 1)

    if mode == 'bg-pair':
        core.check(tile == 1, '--tile cannot be combined with bg-pair mode')
        eff_scale = scale or smart_work_scale(width, height)
        core.check(1 <= eff_scale <= 64 and eff_scale * max(width, height) <= MAX_RENDER_SIDE,
                   f'Invalid scale: 1..64, max {MAX_RENDER_SIDE} px per side')
        light = render_image(doc, mode='clean', background='#FFFFFF', scale=eff_scale, region=region)
        dark = render_image(doc, mode='clean', background='#232732', scale=eff_scale, region=region)
        pad = 12
        header = 24
        panel = Image.new('RGB', (light.width * 2 + pad * 3, light.height + header + pad * 2), (242, 244, 247))
        draw = ImageDraw.Draw(panel)
        font = _load_font(13)
        draw.text((pad, 6), 'Light (#FFFFFF)', fill=(30, 35, 42), font=font)
        draw.text((pad * 2 + light.width, 6), 'Dark (#232732)', fill=(30, 35, 42), font=font)
        panel.paste(light, (pad, header + pad // 2))
        panel.paste(dark, (pad * 2 + light.width, header + pad // 2))
        return panel

    if mode == 'tile3x3':
        tile = 3
        eff_scale = scale or max(1, min(8, 384 // (max(width, height) * 3) or 1))
        mode = 'clean' if bg_rgb is not None else 'checker'
    elif mode == 'native':
        eff_scale = 1
        mode = 'clean'
    else:
        eff_scale = scale if scale is not None else smart_work_scale(width, height)

    core.check(
        1 <= eff_scale <= 64 and eff_scale * max(width, height) * tile <= MAX_RENDER_SIDE,
        f'Invalid scale/tile: max {MAX_RENDER_SIDE} px per side',
    )

    if mode == 'checker':
        image = _render_checker_image(doc, region, colors, eff_scale, inner_mode='checker', grid=grid)
    else:
        image = Image.new('RGBA', (width, height))
        use_colors = [(0, 0, 0, rgba[3]) for rgba in colors] if mode == 'silhouette' else colors
        image.putdata([
            use_colors[index]
            for row in grid[top - 1:top - 1 + height]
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
        if eff_scale > 1:
            image = image.resize((width * eff_scale, height * eff_scale), Image.Resampling.NEAREST)
        if mode == 'grid':
            image = _apply_grid_overlay(image, width, height, eff_scale)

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
    from PIL import Image, ImageDraw

    core.check(
        before['width'] == after['width'] and before['height'] == after['height'],
        'Cannot compare canvases of different dimensions',
    )
    eff_scale = scale or smart_work_scale(after['width'], after['height'])
    mode = 'clean' if background else 'checker'
    left_img = render_image(before, mode=mode, background=background, scale=eff_scale).convert('RGB')
    right_img = render_image(after, mode=mode, background=background, scale=eff_scale).convert('RGB')

    panels = [(labels[0], left_img), (labels[1], right_img)]
    diff_info = core.compute_diff(before, after)

    if include_diff:
        w, h = after['width'], after['height']
        changed_set = set(diff_info['changed_ids'])
        a_colors = _palette_rgba(after)
        after_grid = core.composite_grid(after)
        diff_px: list[tuple[int, int, int]] = []
        for y0 in range(h):
            for x0 in range(w):
                cell_id = y0 * w + x0 + 1
                idx = after_grid[y0][x0]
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
        draw.text((x, 6), title, fill=(32, 37, 45), font=font)
        draw.rectangle(
            (x - 1, header + pad // 2 - 1, x + img.width, header + pad // 2 + img.height),
            outline=(210, 214, 220),
        )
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
    """Compose a human-oriented modular review sheet from real existing stages.

    If ref_image_path is given, it is pasted unmodified strictly as a display
    thumbnail for human visual comparison.
    """
    from PIL import Image, ImageDraw

    core.check(1 <= len(canvases) <= 8, 'Board accepts 1..8 stage canvases')

    card_inner = 224
    card_w = card_inner + 32
    pad = 18
    header_h = 46
    swatch_top_rel = 40 + card_inner + 8
    statuses = [core.canvas_status(doc) for _, doc in canvases]
    swatch_layouts: list[tuple[list[str], int, int, int]] = []
    max_rows = 0
    for st in statuses:
        used_hex = [entry['v'] for entry in st['palette'] if entry['i'] > 0 and entry['count'] > 0]
        if used_hex:
            sw_w = max(3, min(12, 180 // len(used_hex)))
            per_row = max(1, 180 // sw_w)
            rows = (len(used_hex) + per_row - 1) // per_row
        else:
            sw_w, per_row, rows = 4, 1, 0
        swatch_layouts.append((used_hex, sw_w, per_row, rows))
        max_rows = max(max_rows, rows)
    card_h = max(card_inner + 110, swatch_top_rel + max_rows * 13 + 44)

    total_cards = len(canvases) + (1 if ref_image_path else 0)
    total_w = total_cards * card_w + (total_cards + 1) * pad
    total_h = header_h + card_h + pad * 2

    sheet = Image.new('RGB', (total_w, total_h), (250, 248, 243))
    draw = ImageDraw.Draw(sheet)
    title_font = _load_font(18)
    label_font = _load_font(14)
    meta_font = _load_font(12)

    draw.text((pad, 13), title, fill=(45, 38, 30), font=title_font)
    draw.line([(pad, header_h - 4), (total_w - pad, header_h - 4)], fill=(214, 200, 178))

    x = pad
    y_top = header_h + pad

    if ref_image_path:
        ref_path = Path(ref_image_path)
        core.check(ref_path.is_file(), f'Reference display image not found: {ref_path}')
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
        x += card_w + pad

    mode = 'clean' if background else 'checker'
    for pos, (label, doc) in enumerate(canvases):
        idx = pos + 1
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
            draw.text((badge_x + 12, y_top + 13), 'REC', fill=(255, 255, 255), font=meta_font)

        max_side = max(doc['width'], doc['height'])
        fit_scale = scale or max(1, min(16, (card_inner - 16) // max_side))
        while fit_scale > 1 and max_side * fit_scale > card_inner:
            fit_scale -= 1
        preview = render_image(doc, mode=mode, background=background, scale=fit_scale).convert('RGB')
        px = x + (card_w - preview.width) // 2
        py = y_top + 40 + (card_inner - preview.height) // 2
        draw.rectangle((px - 1, py - 1, px + preview.width, py + preview.height), outline=(224, 224, 224))
        sheet.paste(preview, (px, py))

        if doc['width'] <= 64 and doc['height'] <= 64:
            native = render_image(doc, mode=mode, background=background, scale=1).convert('RGB')
            nx = x + card_w - native.width - 14
            ny = y_top + card_h - 62
            draw.rectangle((nx - 2, ny - 2, nx + native.width + 1, ny + native.height + 1),
                           outline=(180, 180, 180), fill=(255, 255, 255))
            sheet.paste(native, (nx, ny))

        st = statuses[pos]
        used_hex, sw_w, per_row, _ = swatch_layouts[pos]
        sw_x = x + 14
        sw_y = y_top + swatch_top_rel
        for sw_i, hex_c in enumerate(used_hex):
            col = sw_i % per_row
            row = sw_i // per_row
            sx0 = sw_x + col * sw_w
            sy0 = sw_y + row * 13
            draw.rectangle((sx0, sy0, sx0 + sw_w - 1, sy0 + 12), fill=core.parse_rgb(hex_c))
        obj_part = f" | {len(doc['objects'])} obj" if doc['objects'] else ''
        meta = f"{st['width']}x{st['height']} | {st['used_colors']}c | {st['opaque_cells']}px{obj_part}"
        draw.text((x + 14, y_top + card_h - 28), meta, fill=(100, 95, 88), font=meta_font)
        x += card_w + pad

    return sheet


def save_png_atomic(image, target: Path | str) -> tuple[int, int]:
    out_path = Path(target)
    core.check(out_path.suffix.lower() == '.png', 'Output must end in .png')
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


# ---------------------------------------------------------------------------
# Auto-Preview Workspace Management
# ---------------------------------------------------------------------------

def clear_stale_previews(work_dir: Path) -> None:
    if not work_dir.exists():
        return
    for name in (
        'latest-native.png',
        'latest-clean.png',
        'latest-checker.png',
        'latest-compare.png',
        'latest-focus.png',
    ):
        (work_dir / name).unlink(missing_ok=True)


def _write_preview_state(work_dir: Path, payload: dict[str, Any]) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    state_path = work_dir / 'preview-state.json'
    data = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    with tempfile.NamedTemporaryFile(dir=work_dir, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(data, encoding='utf-8')
        os.replace(tmp, state_path)
    finally:
        tmp.unlink(missing_ok=True)


def compute_focus_region(
    doc: dict[str, Any],
    bbox: tuple[int, int, int, int] | None,
    visual_changed: int,
    padding: int = 2,
) -> tuple[int, int, int, int] | None:
    if not bbox or visual_changed <= 0:
        return None
    bx, by, bw, bh = bbox
    w, h = doc['width'], doc['height']
    if visual_changed >= (w * h) * 0.6 and w * h > 256:
        return None
    left = max(1, bx - padding)
    top = max(1, by - padding)
    right = min(w, bx + bw - 1 + padding)
    bottom = min(h, by + bh - 1 + padding)
    rw, rh = right - left + 1, bottom - top + 1
    if rw * rh > 256:
        return None
    if rw == w and rh == h and w * h <= 256 and visual_changed > (w * h) * 0.4:
        return None
    return (left, top, rw, rh)


def _refresh_work_previews_impl(
    canvas_path: Path | str,
    doc: dict[str, Any],
    *,
    previous_doc: dict[str, Any] | None = None,
    diff: dict[str, Any] | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    work_dir = core.work_dir_for(canvas_path)
    rev = doc['state']['rev']

    # Always remove previous previews first so stale images can never masquerade as current.
    clear_stale_previews(work_dir)

    if not enabled:
        _write_preview_state(work_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'previews_rendered': False,
            'reason': 'disabled',
            'files': {},
        })
        return {'files': {}, 'error': None}

    scale = smart_work_scale(doc['width'], doc['height'])
    generated: dict[str, str] = {}
    try:
        native_path = work_dir / 'latest-native.png'
        clean_path = work_dir / 'latest-clean.png'
        checker_path = work_dir / 'latest-checker.png'

        save_png_atomic(render_image(doc, mode='native'), native_path)
        save_png_atomic(render_image(doc, mode='clean', scale=scale), clean_path)
        save_png_atomic(render_image(doc, mode='checker', scale=scale), checker_path)

        generated['native'] = str(native_path)
        generated['clean'] = str(clean_path)
        generated['checker'] = str(checker_path)

        if previous_doc is not None and diff is not None and diff.get('visual_changed', 0) > 0:
            compare_path = work_dir / 'latest-compare.png'
            save_png_atomic(
                render_compare_image(
                    previous_doc,
                    doc,
                    scale=scale,
                    include_diff=False,
                    labels=(f"Prev (r{previous_doc['state']['rev']})", f'Current (r{rev})'),
                ),
                compare_path,
            )
            generated['compare'] = str(compare_path)

            focus_region = compute_focus_region(doc, diff.get('bbox'), diff['visual_changed'])
            if focus_region is not None:
                focus_path = work_dir / 'latest-focus.png'
                save_png_atomic(
                    render_image(doc, mode='numbered', scale=1, region=focus_region, allow_large_numbered=True),
                    focus_path,
                )
                generated['focus'] = str(focus_path)

        _write_preview_state(work_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'width': doc['width'],
            'height': doc['height'],
            'scale': scale,
            'previews_rendered': True,
            'files': generated,
        })
        return {'files': generated, 'error': None}
    except Exception as error:
        clear_stale_previews(work_dir)
        _write_preview_state(work_dir, {
            'canvas': str(canvas_path),
            'rev': rev,
            'previews_rendered': False,
            'error': str(error),
            'files': {},
        })
        return {'files': {}, 'error': str(error)}


def refresh_work_previews(
    canvas_path: Path | str,
    doc: dict[str, Any],
    *,
    previous_doc: dict[str, Any] | None = None,
    diff: dict[str, Any] | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """Refresh previews under the canvas write lock; never overwrite a newer revision."""
    path = Path(canvas_path)
    try:
        with core.canvas_write_lock(path):
            if path.is_file():
                try:
                    disk = core.load_canvas(path)
                except Exception:
                    disk = None
                if disk is not None and disk['state']['rev'] != doc['state']['rev']:
                    return {'files': {}, 'error': None, 'stale': True}
            return _refresh_work_previews_impl(
                path, doc, previous_doc=previous_doc, diff=diff, enabled=enabled
            )
    except (OSError, ValueError) as error:
        return {'files': {}, 'error': str(error)}
