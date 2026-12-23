#!/usr/bin/env python3
"""Generate top-view 2D floor plan images on a meter coordinate grid from output.json."""

import argparse
import html
import json
import math
from pathlib import Path

FT_TO_M = 0.3048

ROOM_COLORS = {
    "living_room": ("#dbeafe", "#1d4ed8"),
    "master_bedroom": ("#ede9fe", "#6d28d9"),
    "bedroom": ("#e0e7ff", "#4338ca"),
    "bathroom": ("#cffafe", "#0e7490"),
    "kitchen": ("#fef3c7", "#b45309"),
    "dining": ("#ffedd5", "#c2410c"),
    "garage": ("#e2e8f0", "#334155"),
    "balcony": ("#dcfce7", "#15803d"),
    "study": ("#fae8ff", "#a21caf"),
    "staircase": ("#f1f5f9", "#475569"),
    "corridor": ("#f8fafc", "#64748b"),
}

DEFAULT_COLOR = ("#f1f5f9", "#334155")


def grid_steps(max_dim_m):
    if max_dim_m <= 16:
        return 0.5, 1.0
    if max_dim_m <= 30:
        return 1.0, 2.0
    if max_dim_m <= 60:
        return 2.0, 5.0
    return 5.0, 10.0


def fmt_m(val, decimals=2):
    rounded = round(float(val), decimals)
    if abs(rounded - round(rounded)) < 1e-9:
        return f"{int(round(rounded))}"
    return f"{rounded:.{decimals}f}".rstrip("0").rstrip(".")


def normalize_to_meters(data):
    inp = data.get("input") or {}
    summary = data.get("summary") or {}
    raw_rooms = data.get("rooms") or []

    unit = summary.get("unit") or inp.get("unit") or "m"
    factor = FT_TO_M if unit == "ft" else 1.0

    def m(val, fallback=0.0):
        try:
            return float(val) * factor
        except (TypeError, ValueError):
            return float(fallback) * factor

    plot_w = m(summary.get("plot_width") or inp.get("plot_width"), 12.0)
    plot_l = m(summary.get("plot_length") or inp.get("plot_length"), 15.0)
    if plot_w <= 0:
        plot_w = max((m(r.get("x", 0)) + m(r.get("width", 1)) for r in raw_rooms), default=12.0) + 1.0
    if plot_l <= 0:
        plot_l = max((m(r.get("y", 0)) + m(r.get("height", 1)) for r in raw_rooms), default=15.0) + 1.0

    if raw_rooms:
        min_x = min(m(r["x"]) for r in raw_rooms)
        min_y = min(m(r["y"]) for r in raw_rooms)
        max_x = max(m(r["x"]) + m(r["width"]) for r in raw_rooms)
        max_y = max(m(r["y"]) + m(r["height"]) for r in raw_rooms)
        bx, by, bw, bh = min_x, min_y, max_x - min_x, max_y - min_y
    else:
        bx = m(inp.get("setback_left"), 1.0)
        by = m(inp.get("setback_front"), 1.5)
        bw = max(0.0, plot_w - bx - m(inp.get("setback_right"), 1.0))
        bh = max(0.0, plot_l - by - m(inp.get("setback_rear"), 1.0))

    rooms = []
    for r in raw_rooms:
        rx = m(r.get("x", 0))
        ry = m(r.get("y", 0))
        rw = m(r.get("width", 0))
        rh = m(r.get("height", 0))
        doors = [
            {
                "id": d.get("id", "D"),
                "wall": d.get("wall", "south"),
                "offset": m(d.get("offset", 0)),
                "width": m(d.get("width", 0.9)),
                "height": m(d.get("height", 2.1)),
                "connects_to": d.get("connects_to", ""),
            }
            for d in (r.get("doors") or [])
        ]
        windows = [
            {
                "id": w.get("id", "W"),
                "wall": w.get("wall", "north"),
                "offset": m(w.get("offset", 0)),
                "width": m(w.get("width", 1.2)),
                "height": m(w.get("height", 1.2)),
                "sill_height": m(w.get("sill_height", 0.9)),
            }
            for w in (r.get("windows") or [])
        ]
        rooms.append({
            "id": str(r.get("id", "RM")),
            "type": str(r.get("type", "room")),
            "label": str(r.get("label") or r.get("type", "Room").replace("_", " ").title()),
            "x": round(rx, 3),
            "y": round(ry, 3),
            "width": round(rw, 3),
            "height": round(rh, 3),
            "floor": int(r.get("floor", 1)),
            "area": round(rw * rh, 2),
            "doors": doors,
            "windows": windows,
        })

    meta = {
        "source_unit": unit,
        "location": summary.get("location") or inp.get("location") or "Unspecified",
        "weather": summary.get("weather") or inp.get("weather") or "unspecified",
        "terrain": summary.get("terrain") or inp.get("terrain") or "flat",
        "slope_angle_deg": summary.get("slope_angle_deg", inp.get("slope_angle_deg", 0)),
        "facing": summary.get("facing") or inp.get("facing") or "north",
        "plot_width": round(plot_w, 3),
        "plot_length": round(plot_l, 3),
        "bx": round(bx, 3),
        "by": round(by, 3),
        "bw": round(bw, 3),
        "bh": round(bh, 3),
        "total_floors": max((r["floor"] for r in rooms), default=1),
    }
    return meta, rooms


def build_floor_svg(meta, floor_num, floor_rooms):
    pw = meta["plot_width"]
    pl = meta["plot_length"]
    max_dim = max(pw, pl, 1.0)
    minor_step, major_step = grid_steps(max_dim)

    target_draw = 640.0
    scale = max(12.0, min(68.0, min(target_draw / max(pw, 0.1), target_draw / max(pl, 0.1))))
    draw_w = pw * scale
    draw_h = pl * scale

    pad_left = 82.0
    pad_top = 112.0
    pad_bottom = 92.0
    gap_side = 36.0
    sidebar_w = 344.0
    pad_right = 28.0

    svg_w = int(math.ceil(pad_left + draw_w + gap_side + sidebar_w + pad_right))
    rows_needed_h = 175 + len(floor_rooms) * 32 + 175
    svg_h = int(math.ceil(max(pad_top + draw_h + pad_bottom, rows_needed_h)))

    def sx(x_m):
        return pad_left + x_m * scale

    def sy(y_m):
        return pad_top + (pl - y_m) * scale

    def line(x1, y1, x2, y2, stroke="#cbd5e1", sw=1.0, dash=None, opacity=None):
        extra = ""
        if dash:
            extra += f' stroke-dasharray="{dash}"'
        if opacity is not None:
            extra += f' opacity="{opacity}"'
        return f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{stroke}" stroke-width="{sw}"{extra} />'

    def esc(val):
        return html.escape(str(val))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}" font-family="Inter, DejaVu Sans, Liberation Sans, Arial, sans-serif">',
        '<defs>',
        '  <pattern id="plotHatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">',
        '    <line x1="0" y1="0" x2="0" y2="8" stroke="#e2e8f0" stroke-width="1.2" />',
        '  </pattern>',
        '</defs>',
        f'<rect x="0" y="0" width="{svg_w}" height="{svg_h}" fill="#f8fafc" />',
        f'<rect x="0" y="0" width="{svg_w}" height="68" fill="#0f172a" />',
        f'<text x="26" y="30" fill="#f8fafc" font-size="20" font-weight="700">Habitat Studio — 2D Top-View Floor Plan (Floor {floor_num} of {meta["total_floors"]})</text>',
        (
            f'<text x="26" y="51" fill="#94a3b8" font-size="12">'
            f'Plot: {fmt_m(pw)} × {fmt_m(pl)} m ({fmt_m(pw * pl, 1)} m²)  |  '
            f'Facing: {esc(meta["facing"].title())}  |  '
            f'Terrain: {esc(meta["terrain"].title())}'
            + (f' ({fmt_m(meta["slope_angle_deg"], 1)}°)' if meta["terrain"] == "sloped" else "")
            + f'  |  Climate: {esc(meta["weather"].title())}  |  '
            f'Coordinates in Meters (m)'
            + (f' [converted from {meta["source_unit"]}]' if meta["source_unit"] != "m" else "")
            + '</text>'
        ),
        f'<rect x="{pad_left:.2f}" y="{pad_top:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" fill="#ffffff" stroke="#94a3b8" stroke-width="1.2" />',
        f'<rect x="{pad_left:.2f}" y="{pad_top:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" fill="url(#plotHatch)" opacity="0.6" />',
    ]

    eps = 1e-6
    x = 0.0
    while x <= pw + eps:
        xx = sx(min(x, pw))
        is_major = abs((x / major_step) - round(x / major_step)) < 1e-4
        parts.append(line(xx, pad_top, xx, pad_top + draw_h, stroke="#cbd5e1" if is_major else "#e2e8f0", sw=1.0 if is_major else 0.5))
        if is_major:
            lbl = fmt_m(x, 1)
            parts.append(f'<text x="{xx:.2f}" y="{pad_top + draw_h + 18:.2f}" text-anchor="middle" fill="#334155" font-size="10.5" font-weight="600">{lbl}m</text>')
            parts.append(f'<text x="{xx:.2f}" y="{pad_top - 8:.2f}" text-anchor="middle" fill="#64748b" font-size="9.5">{lbl}m</text>')
            parts.append(line(xx, pad_top + draw_h, xx, pad_top + draw_h + 5, stroke="#475569", sw=1.1))
            parts.append(line(xx, pad_top - 4, xx, pad_top, stroke="#64748b", sw=0.9))
        x += minor_step
    if abs((pw / major_step) - round(pw / major_step)) >= 1e-4:
        xx = sx(pw)
        parts.append(f'<text x="{xx:.2f}" y="{pad_top + draw_h + 32:.2f}" text-anchor="middle" fill="#0f172a" font-size="9.5" font-weight="700">{fmt_m(pw)}m</text>')

    y = 0.0
    while y <= pl + eps:
        yy = sy(min(y, pl))
        is_major = abs((y / major_step) - round(y / major_step)) < 1e-4
        parts.append(line(pad_left, yy, pad_left + draw_w, yy, stroke="#cbd5e1" if is_major else "#e2e8f0", sw=1.0 if is_major else 0.5))
        if is_major:
            lbl = fmt_m(y, 1)
            parts.append(f'<text x="{pad_left - 9:.2f}" y="{yy + 3.5:.2f}" text-anchor="end" fill="#334155" font-size="10.5" font-weight="600">{lbl}m</text>')
            parts.append(line(pad_left - 5, yy, pad_left, yy, stroke="#475569", sw=1.1))
        y += minor_step
    if abs((pl / major_step) - round(pl / major_step)) >= 1e-4:
        yy = sy(pl)
        parts.append(f'<text x="{pad_left - 9:.2f}" y="{yy - 7:.2f}" text-anchor="end" fill="#0f172a" font-size="9.5" font-weight="700">{fmt_m(pl)}m</text>')

    parts.append(
        f'<rect x="{pad_left:.2f}" y="{pad_top:.2f}" width="{draw_w:.2f}" height="{draw_h:.2f}" '
        f'fill="none" stroke="#0f172a" stroke-width="2" stroke-dasharray="8,5" />'
    )

    bx, by, bw, bh = meta["bx"], meta["by"], meta["bw"], meta["bh"]
    parts.append(
        f'<rect x="{sx(bx):.2f}" y="{sy(by + bh):.2f}" width="{bw * scale:.2f}" height="{bh * scale:.2f}" '
        f'fill="#ffffff" stroke="#475569" stroke-width="1.2" />'
    )

    parts.append(
        f'<text x="{pad_left + draw_w / 2:.2f}" y="{pad_top + draw_h + 50:.2f}" '
        f'text-anchor="middle" fill="#0f172a" font-size="12" font-weight="700">X Coordinate (meters) — East →</text>'
    )
    axis_y_cx = 22.0
    axis_y_cy = pad_top + draw_h / 2
    parts.append(
        f'<text x="{axis_y_cx:.2f}" y="{axis_y_cy:.2f}" text-anchor="middle" fill="#0f172a" font-size="12" '
        f'font-weight="700" transform="rotate(-90 {axis_y_cx:.2f} {axis_y_cy:.2f})">Y Coordinate (meters) — North →</text>'
    )

    for r in floor_rooms:
        fill, stroke = ROOM_COLORS.get(r["type"], DEFAULT_COLOR)
        rx = sx(r["x"])
        ry = sy(r["y"] + r["height"])
        rw_px = r["width"] * scale
        rh_px = r["height"] * scale
        parts.append(
            f'<rect x="{rx:.2f}" y="{ry:.2f}" width="{rw_px:.2f}" height="{rh_px:.2f}" '
            f'fill="{fill}" stroke="#1e293b" stroke-width="2.2" />'
        )
        if rw_px > 10 and rh_px > 10:
            parts.append(
                f'<rect x="{rx + 2:.2f}" y="{ry + 2:.2f}" width="{rw_px - 4:.2f}" height="{rh_px - 4:.2f}" '
                f'fill="none" stroke="{stroke}" stroke-width="0.9" opacity="0.55" />'
            )

    for r in floor_rooms:
        for d in r["doors"]:
            wall = d["wall"]
            off = max(0.0, float(d["offset"]))
            dw_m = max(0.2, float(d["width"]))
            rad_px = min(dw_m * scale, r["width"] * scale * 0.72, r["height"] * scale * 0.72)

            if wall == "south":
                hx, hy = sx(r["x"] + off), sy(r["y"])
                ex, ey = sx(r["x"] + off + dw_m), sy(r["y"])
                ox, oy = hx, hy - rad_px
                parts.append(line(hx, hy, ex, ey, stroke="#ffffff", sw=4.2))
                parts.append(line(hx, hy, ox, oy, stroke="#b45309", sw=1.8))
                parts.append(f'<path d="M {hx + rad_px:.2f} {hy:.2f} A {rad_px:.2f} {rad_px:.2f} 0 0 0 {ox:.2f} {oy:.2f}" fill="none" stroke="#b45309" stroke-width="1.1" stroke-dasharray="3,2" />')
            elif wall == "north":
                hx, hy = sx(r["x"] + off), sy(r["y"] + r["height"])
                ex, ey = sx(r["x"] + off + dw_m), sy(r["y"] + r["height"])
                ox, oy = hx, hy + rad_px
                parts.append(line(hx, hy, ex, ey, stroke="#ffffff", sw=4.2))
                parts.append(line(hx, hy, ox, oy, stroke="#b45309", sw=1.8))
                parts.append(f'<path d="M {hx + rad_px:.2f} {hy:.2f} A {rad_px:.2f} {rad_px:.2f} 0 0 1 {ox:.2f} {oy:.2f}" fill="none" stroke="#b45309" stroke-width="1.1" stroke-dasharray="3,2" />')
            elif wall == "west":
                hx, hy = sx(r["x"]), sy(r["y"] + off)
                ex, ey = sx(r["x"]), sy(r["y"] + off + dw_m)
                ox, oy = hx + rad_px, hy
                parts.append(line(hx, hy, ex, ey, stroke="#ffffff", sw=4.2))
                parts.append(line(hx, hy, ox, oy, stroke="#b45309", sw=1.8))
                parts.append(f'<path d="M {hx:.2f} {hy - rad_px:.2f} A {rad_px:.2f} {rad_px:.2f} 0 0 1 {ox:.2f} {oy:.2f}" fill="none" stroke="#b45309" stroke-width="1.1" stroke-dasharray="3,2" />')
            elif wall == "east":
                hx, hy = sx(r["x"] + r["width"]), sy(r["y"] + off)
                ex, ey = sx(r["x"] + r["width"]), sy(r["y"] + off + dw_m)
                ox, oy = hx - rad_px, hy
                parts.append(line(hx, hy, ex, ey, stroke="#ffffff", sw=4.2))
                parts.append(line(hx, hy, ox, oy, stroke="#b45309", sw=1.8))
                parts.append(f'<path d="M {hx:.2f} {hy - rad_px:.2f} A {rad_px:.2f} {rad_px:.2f} 0 0 0 {ox:.2f} {oy:.2f}" fill="none" stroke="#b45309" stroke-width="1.1" stroke-dasharray="3,2" />')

    for r in floor_rooms:
        for w in r["windows"]:
            wall = w["wall"]
            off = max(0.0, float(w["offset"]))
            ww_m = max(0.2, float(w["width"]))
            if wall in ("south", "north"):
                wy = sy(r["y"]) if wall == "south" else sy(r["y"] + r["height"])
                x1, x2 = sx(r["x"] + off), sx(r["x"] + off + ww_m)
                parts.append(f'<rect x="{x1:.2f}" y="{wy - 3:.2f}" width="{max(1.0, x2 - x1):.2f}" height="6" fill="#38bdf8" stroke="#0369a1" stroke-width="1.1" />')
                parts.append(line(x1, wy, x2, wy, stroke="#e0f2fe", sw=1.1))
            else:
                wx = sx(r["x"]) if wall == "west" else sx(r["x"] + r["width"])
                y1, y2 = sy(r["y"] + off + ww_m), sy(r["y"] + off)
                parts.append(f'<rect x="{wx - 3:.2f}" y="{y1:.2f}" width="6" height="{max(1.0, y2 - y1):.2f}" fill="#38bdf8" stroke="#0369a1" stroke-width="1.1" />')
                parts.append(line(wx, y1, wx, y2, stroke="#e0f2fe", sw=1.1))

    for r in floor_rooms:
        _, stroke = ROOM_COLORS.get(r["type"], DEFAULT_COLOR)
        rx = sx(r["x"])
        ry = sy(r["y"] + r["height"])
        rw_px = r["width"] * scale
        rh_px = r["height"] * scale
        cx = rx + rw_px / 2
        cy = ry + rh_px / 2

        sw_x, sw_y = sx(r["x"]), sy(r["y"])
        parts.append(f'<circle cx="{sw_x:.2f}" cy="{sw_y:.2f}" r="2.7" fill="#0f172a" />')
        if rw_px >= 68 and rh_px >= 42:
            parts.append(f'<text x="{sw_x + 4:.2f}" y="{sw_y - 5:.2f}" fill="#334155" font-size="8.2" font-family="monospace">({fmt_m(r["x"])},{fmt_m(r["y"])})</text>')

        title_fs = max(8.0, min(11.5, rw_px / 11.5))
        sub_fs = max(7.5, min(9.5, rw_px / 13.5))
        if rw_px >= 58 and rh_px >= 58:
            parts.append(f'<text x="{cx:.2f}" y="{cy - 10:.2f}" text-anchor="middle" fill="#0f172a" font-size="{title_fs:.1f}" font-weight="700">{esc(r["label"])}</text>')
            parts.append(f'<text x="{cx:.2f}" y="{cy + 4:.2f}" text-anchor="middle" fill="{stroke}" font-size="{sub_fs:.1f}" font-weight="600">{fmt_m(r["width"])}×{fmt_m(r["height"])} m</text>')
            parts.append(f'<text x="{cx:.2f}" y="{cy + 17:.2f}" text-anchor="middle" fill="#334155" font-size="{max(7.2, sub_fs - 0.5):.1f}">{fmt_m(r["area"], 1)} m²</text>')
        elif rw_px >= 44 and rh_px >= 34:
            parts.append(f'<text x="{cx:.2f}" y="{cy - 2:.2f}" text-anchor="middle" fill="#0f172a" font-size="8.3" font-weight="700">{esc(r["id"])}</text>')
            parts.append(f'<text x="{cx:.2f}" y="{cy + 9:.2f}" text-anchor="middle" fill="{stroke}" font-size="7.7">{fmt_m(r["width"])}×{fmt_m(r["height"])}m</text>')
        else:
            parts.append(f'<text x="{cx:.2f}" y="{cy + 3:.2f}" text-anchor="middle" fill="#0f172a" font-size="7.5" font-weight="700">{esc(r["id"])}</text>')

    ox0, oy0 = sx(0), sy(0)
    parts.append(f'<circle cx="{ox0:.2f}" cy="{oy0:.2f}" r="4.5" fill="#dc2626" />')
    parts.append(f'<text x="{ox0 - 9:.2f}" y="{oy0 + 18:.2f}" text-anchor="end" fill="#b91c1c" font-size="9.2" font-weight="700">(0,0)</text>')

    sb_y = pad_top + draw_h + 70
    sb_m = 2.0 if max_dim <= 20 else (5.0 if max_dim <= 50 else 10.0)
    sb_px = sb_m * scale
    parts.append(line(pad_left, sb_y, pad_left + sb_px, sb_y, stroke="#0f172a", sw=3.2))
    parts.append(line(pad_left, sb_y - 5, pad_left, sb_y + 5, stroke="#0f172a", sw=1.8))
    parts.append(line(pad_left + sb_px, sb_y - 5, pad_left + sb_px, sb_y + 5, stroke="#0f172a", sw=1.8))
    parts.append(f'<text x="{pad_left + sb_px + 8:.2f}" y="{sb_y + 4:.2f}" fill="#0f172a" font-size="10.5" font-weight="600">{fmt_m(sb_m)} meters</text>')

    sb_x = pad_left + draw_w + gap_side
    parts.append(f'<rect x="{sb_x:.2f}" y="{pad_top:.2f}" width="{sidebar_w:.2f}" height="{svg_h - pad_top - 24:.2f}" rx="8" fill="#ffffff" stroke="#cbd5e1" stroke-width="1.2" />')

    nx, ny = sb_x + sidebar_w - 40, pad_top + 42
    parts.append(f'<circle cx="{nx:.2f}" cy="{ny:.2f}" r="22" fill="#f1f5f9" stroke="#334155" stroke-width="1.2" />')
    parts.append(f'<polygon points="{nx:.2f},{ny - 15:.2f} {nx - 6:.2f},{ny + 6:.2f} {nx:.2f},{ny + 2:.2f}" fill="#0f172a" />')
    parts.append(f'<polygon points="{nx:.2f},{ny - 15:.2f} {nx + 6:.2f},{ny + 6:.2f} {nx:.2f},{ny + 2:.2f}" fill="#94a3b8" />')
    parts.append(f'<text x="{nx:.2f}" y="{ny - 17:.2f}" text-anchor="middle" fill="#0f172a" font-size="9.5" font-weight="800">N</text>')

    ly = pad_top + 26
    parts.append(f'<text x="{sb_x + 14:.2f}" y="{ly:.2f}" fill="#0f172a" font-size="12" font-weight="700">Symbol Legend</text>')
    parts.append(line(sb_x + 14, ly + 17, sb_x + 38, ly + 17, stroke="#0f172a", sw=1.8, dash="6,3"))
    parts.append(f'<text x="{sb_x + 45:.2f}" y="{ly + 21:.2f}" fill="#334155" font-size="10">Plot Boundary (setback hatched)</text>')
    parts.append(line(sb_x + 14, ly + 35, sb_x + 38, ly + 35, stroke="#b45309", sw=2.0))
    parts.append(f'<text x="{sb_x + 45:.2f}" y="{ly + 39:.2f}" fill="#334155" font-size="10">Door &amp; Swing Arc</text>')
    parts.append(f'<rect x="{sb_x + 14:.2f}" y="{ly + 49:.2f}" width="24" height="6" fill="#38bdf8" stroke="#0369a1" stroke-width="1" />')
    parts.append(f'<text x="{sb_x + 45:.2f}" y="{ly + 56:.2f}" fill="#334155" font-size="10">Window (exterior wall)</text>')
    parts.append(f'<circle cx="{sb_x + 26:.2f}" cy="{ly + 71:.2f}" r="3.2" fill="#0f172a" />')
    parts.append(f'<text x="{sb_x + 45:.2f}" y="{ly + 75:.2f}" fill="#334155" font-size="10">Room Origin Corner (x, y) in m</text>')

    ty = pad_top + 126
    parts.append(line(sb_x + 12, ty - 14, sb_x + sidebar_w - 12, ty - 14, stroke="#e2e8f0", sw=1.0))
    parts.append(f'<text x="{sb_x + 14:.2f}" y="{ty + 2:.2f}" fill="#0f172a" font-size="12" font-weight="700">Floor {floor_num} Room Schedule (meters)</text>')
    hy_hdr = ty + 24
    parts.append(f'<rect x="{sb_x + 10:.2f}" y="{hy_hdr - 14:.2f}" width="{sidebar_w - 20:.2f}" height="20" fill="#e2e8f0" rx="3" />')
    parts.append(f'<text x="{sb_x + 16:.2f}" y="{hy_hdr:.2f}" fill="#0f172a" font-size="9.2" font-weight="700">Room</text>')
    parts.append(f'<text x="{sb_x + 148:.2f}" y="{hy_hdr:.2f}" fill="#0f172a" font-size="9.2" font-weight="700">(x, y) m</text>')
    parts.append(f'<text x="{sb_x + 228:.2f}" y="{hy_hdr:.2f}" fill="#0f172a" font-size="9.2" font-weight="700">W × H m</text>')
    parts.append(f'<text x="{sb_x + 326:.2f}" y="{hy_hdr:.2f}" text-anchor="end" fill="#0f172a" font-size="9.2" font-weight="700">Area</text>')

    row_y = hy_hdr + 22
    total_area = 0.0
    for idx, r in enumerate(floor_rooms):
        total_area += r["area"]
        fill, stroke = ROOM_COLORS.get(r["type"], DEFAULT_COLOR)
        if idx % 2 == 1:
            parts.append(f'<rect x="{sb_x + 10:.2f}" y="{row_y - 14:.2f}" width="{sidebar_w - 20:.2f}" height="29" fill="#f8fafc" />')
        parts.append(f'<rect x="{sb_x + 15:.2f}" y="{row_y - 8:.2f}" width="8" height="8" rx="1.5" fill="{fill}" stroke="{stroke}" stroke-width="1.2" />')
        short_name = r["label"] if len(r["label"]) <= 18 else r["label"][:17] + "…"
        parts.append(f'<text x="{sb_x + 28:.2f}" y="{row_y - 1:.2f}" fill="#0f172a" font-size="9.3" font-weight="600">{esc(short_name)}</text>')
        parts.append(f'<text x="{sb_x + 28:.2f}" y="{row_y + 10:.2f}" fill="#64748b" font-size="7.8" font-family="monospace">{esc(r["id"])}  D:{len(r["doors"])} W:{len(r["windows"])}</text>')
        parts.append(f'<text x="{sb_x + 148:.2f}" y="{row_y + 3:.2f}" fill="#334155" font-size="8.8" font-family="monospace">({fmt_m(r["x"])},{fmt_m(r["y"])})</text>')
        parts.append(f'<text x="{sb_x + 228:.2f}" y="{row_y + 3:.2f}" fill="#334155" font-size="8.8" font-family="monospace">{fmt_m(r["width"])}×{fmt_m(r["height"])}</text>')
        parts.append(f'<text x="{sb_x + 326:.2f}" y="{row_y + 3:.2f}" text-anchor="end" fill="#0f172a" font-size="8.8" font-weight="600">{fmt_m(r["area"], 1)}m²</text>')
        row_y += 31

    parts.append(line(sb_x + 12, row_y - 10, sb_x + sidebar_w - 12, row_y - 10, stroke="#94a3b8", sw=1.1))
    parts.append(f'<text x="{sb_x + 16:.2f}" y="{row_y + 8:.2f}" fill="#0f172a" font-size="10" font-weight="700">Floor {floor_num} Total Built Area</text>')
    parts.append(f'<text x="{sb_x + 326:.2f}" y="{row_y + 8:.2f}" text-anchor="end" fill="#0f172a" font-size="10" font-weight="700">{fmt_m(total_area, 2)} m²</text>')

    parts.append('</svg>')
    return "\n".join(parts)


def try_render_png(meta, floor_num, floor_rooms, png_path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.patches as patches
    except ImportError:
        return False

    pw, pl = meta["plot_width"], meta["plot_length"]
    _, major_step = grid_steps(max(pw, pl, 1.0))

    fig, ax = plt.subplots(figsize=(9, max(6.0, min(11.0, 9.0 * pl / max(pw, 1.0)))))
    ax.set_facecolor("#ffffff")
    fig.patch.set_facecolor("#f8fafc")

    ax.add_patch(patches.Rectangle((0, 0), pw, pl, fill=True, facecolor="#f1f5f9", edgecolor="#0f172a", linewidth=1.8, linestyle="--", hatch="///", alpha=0.45))

    for r in floor_rooms:
        fill, stroke = ROOM_COLORS.get(r["type"], DEFAULT_COLOR)
        ax.add_patch(patches.Rectangle((r["x"], r["y"]), r["width"], r["height"], facecolor=fill, edgecolor="#1e293b", linewidth=1.8, zorder=3))
        ax.add_patch(patches.Rectangle((r["x"], r["y"]), r["width"], r["height"], facecolor="none", edgecolor=stroke, linewidth=0.7, alpha=0.6, zorder=4))
        cx, cy = r["x"] + r["width"] / 2, r["y"] + r["height"] / 2
        ax.text(cx, cy, f"{r['label']}\n{fmt_m(r['width'])}×{fmt_m(r['height'])} m\n({fmt_m(r['area'],1)} m²)", ha="center", va="center", fontsize=7.5, color="#0f172a", fontweight="bold", zorder=6)
        ax.text(r["x"] + 0.08, r["y"] + 0.08, f"({fmt_m(r['x'])},{fmt_m(r['y'])})", ha="left", va="bottom", fontsize=6.0, color="#334155", zorder=6)

        for d in r["doors"]:
            wall, off, dw_m = d["wall"], float(d["offset"]), float(d["width"])
            rad = min(dw_m, r["width"] * 0.72, r["height"] * 0.72)
            if wall == "south":
                hx, hy = r["x"] + off, r["y"]
                ax.plot([hx, hx + dw_m], [hy, hy], color="#ffffff", lw=3.2, zorder=5)
                ax.plot([hx, hx], [hy, hy + rad], color="#b45309", lw=1.4, zorder=6)
                ax.add_patch(patches.Arc((hx, hy), 2 * rad, 2 * rad, angle=0, theta1=0, theta2=90, color="#b45309", lw=1.0, ls="--", zorder=6))
            elif wall == "north":
                hx, hy = r["x"] + off, r["y"] + r["height"]
                ax.plot([hx, hx + dw_m], [hy, hy], color="#ffffff", lw=3.2, zorder=5)
                ax.plot([hx, hx], [hy, hy - rad], color="#b45309", lw=1.4, zorder=6)
                ax.add_patch(patches.Arc((hx, hy), 2 * rad, 2 * rad, angle=0, theta1=270, theta2=360, color="#b45309", lw=1.0, ls="--", zorder=6))
            elif wall == "west":
                hx, hy = r["x"], r["y"] + off
                ax.plot([hx, hx], [hy, hy + dw_m], color="#ffffff", lw=3.2, zorder=5)
                ax.plot([hx, hx + rad], [hy, hy], color="#b45309", lw=1.4, zorder=6)
                ax.add_patch(patches.Arc((hx, hy), 2 * rad, 2 * rad, angle=0, theta1=0, theta2=90, color="#b45309", lw=1.0, ls="--", zorder=6))
            elif wall == "east":
                hx, hy = r["x"] + r["width"], r["y"] + off
                ax.plot([hx, hx], [hy, hy + dw_m], color="#ffffff", lw=3.2, zorder=5)
                ax.plot([hx, hx - rad], [hy, hy], color="#b45309", lw=1.4, zorder=6)
                ax.add_patch(patches.Arc((hx, hy), 2 * rad, 2 * rad, angle=0, theta1=90, theta2=180, color="#b45309", lw=1.0, ls="--", zorder=6))

        for w in r["windows"]:
            wall, off, ww_m = w["wall"], float(w["offset"]), float(w["width"])
            if wall in ("south", "north"):
                wy = r["y"] if wall == "south" else r["y"] + r["height"]
                ax.plot([r["x"] + off, r["x"] + off + ww_m], [wy, wy], color="#0284c7", lw=3.8, zorder=6)
            else:
                wx = r["x"] if wall == "west" else r["x"] + r["width"]
                ax.plot([wx, wx], [r["y"] + off, r["y"] + off + ww_m], color="#0284c7", lw=3.8, zorder=6)

    xticks = [i * major_step for i in range(int(math.floor(pw / major_step)) + 1)]
    yticks = [i * major_step for i in range(int(math.floor(pl / major_step)) + 1)]
    ax.set_xticks(xticks)
    ax.set_yticks(yticks)
    ax.set_xlim(-0.4, pw + 0.4)
    ax.set_ylim(-0.4, pl + 0.4)
    ax.set_aspect("equal", adjustable="box")
    ax.grid(True, which="both", color="#cbd5e1", linestyle="-", linewidth=0.7, zorder=0)
    ax.set_xlabel("X Coordinate (meters) — East →", fontsize=10, fontweight="bold")
    ax.set_ylabel("Y Coordinate (meters) — North →", fontsize=10, fontweight="bold")
    ax.set_title(f"Habitat Studio — Floor {floor_num} Top View ({fmt_m(pw)} × {fmt_m(pl)} m, {meta['weather'].title()}, {meta['terrain'].title()})", fontsize=11.5, fontweight="bold")

    fig.tight_layout()
    fig.savefig(png_path, dpi=180)
    plt.close(fig)
    return True


def generate_plots(json_path, out_dir, make_png=True):
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    meta, rooms = normalize_to_meters(data)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    for old_file in list(out.glob("floor_*.svg")) + list(out.glob("floor_*.png")):
        old_file.unlink()

    floors = sorted({r["floor"] for r in rooms})
    created = []
    for f in floors:
        frooms = [r for r in rooms if r["floor"] == f]
        svg_file = out / f"floor_{f}.svg"
        svg_file.write_text(build_floor_svg(meta, f, frooms), encoding="utf-8")
        created.append(str(svg_file))
        if make_png:
            png_file = out / f"floor_{f}.png"
            if try_render_png(meta, f, frooms, png_file):
                created.append(str(png_file))
    return created


def main():
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Render 2D top-view floor plans on a meter grid.")
    parser.add_argument("--input", default=str(base_dir / "output.json"), help="Path to output.json")
    parser.add_argument("--out", default=str(base_dir.parent / "frontend" / "plots"), help="Output directory")
    parser.add_argument("--no-png", action="store_true", help="Skip optional matplotlib PNG rendering")
    args = parser.parse_args()

    files = generate_plots(args.input, args.out, make_png=not args.no_png)
    print(f"Generated {len(files)} 2D top-view image(s):")
    for f in files:
        print(f"  - {f}")


if __name__ == "__main__":
    main()
