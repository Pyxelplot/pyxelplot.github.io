#!/usr/bin/env python3
"""Pyxelplot: generate and draw 2D floor plans that match the index.html form.

  generate_layout(form_inputs) -> output dict (input, summary, rooms)
  validate_layout(data)        -> list of mismatches between the inputs and the rooms
  generate_plots(json, dir)    -> floor_N.svg (+ .png if matplotlib is installed)

Conventions: +X = East, +Y = North. Plot Width runs along X, Plot Length along Y.
The front (road) side is the "facing" side; left/right are as seen from the road.
All lengths in the output use the unit chosen in the form (m or ft).
Room counts are totals for the whole building.
"""
import argparse
import html
import json
import math
import shutil
from pathlib import Path

FT_TO_M = 0.3048

# Plots no wider AND no longer than this get no corridor in the first three designs.
NO_CORRIDOR_MAX_WIDTH_M = 10.0
NO_CORRIDOR_MAX_LENGTH_M = 12.0

# form id: (default, min, max)   (lengths: defaults and minimums are in metres)
NUMBERS = {
    "plot_width": (12, 3, None), "plot_length": (15, 3, None),
    "slope_angle_deg": (0, 0, 45),
    "bedrooms": (3, 1, 12), "bathrooms": (2, 1, 10), "floors": (1, 1, 5),
    "living_rooms": (1, 1, 4), "kitchens": (1, 1, 3), "parking_spaces": (1, 0, 4),
    "setback_front": (1.5, 0, None), "setback_rear": (1.0, 0, None),
    "setback_left": (1.0, 0, None), "setback_right": (1.0, 0, None),
    "wall_height": (3.0, 2.4, None),
}
INTEGERS = {"bedrooms", "bathrooms", "floors", "living_rooms", "kitchens", "parking_spaces"}
LENGTHS = {"plot_width", "plot_length", "setback_front", "setback_rear",
           "setback_left", "setback_right", "wall_height"}
CHOICES = {
    "unit": ("m", "ft"),
    "facing": ("north", "south", "east", "west"),
    "terrain": ("flat", "sloped"),
    "weather": ("hot", "humid", "cold", "rainy"),
    "architectural_style": ("modern", "traditional", "minimalist", "tropical"),
}
CHECKS = {"dining_room": True, "has_balcony": True, "study_room": False, "vastu_preference": False}

# type: (label, fill, min depth in m, share of spare depth, front-to-back order)
ROOMS = {
    "garage": ("Parking", "#e2e8f0", 4.5, 3, 0),
    "balcony": ("Balcony", "#dcfce7", 1.2, 2, 1),
    "living_room": ("Living Room", "#dbeafe", 3.0, 16, 2),
    "dining": ("Dining Room", "#ffedd5", 2.2, 9, 3),
    "kitchen": ("Kitchen", "#fef3c7", 2.2, 9, 4),
    "study": ("Study Room", "#fae8ff", 2.2, 7, 5),
    "bedroom": ("Bedroom", "#e0e7ff", 2.8, 12, 6),
    "bathroom": ("Bathroom", "#cffafe", 1.5, 3, 7),
    "master_bedroom": ("Master Bedroom", "#ede9fe", 2.8, 15, 8),
    "staircase": ("Staircase", "#f1f5f9", 3.0, 0, 9),
    "corridor": ("Corridor", "#f8fafc", 0, 0, 9),
}
PUBLIC = {"living_room", "dining", "kitchen"}


# ---------------------------------------------------------------- inputs
def read_inputs(raw):
    """Apply the same defaults, options and limits as index.html."""
    raw = dict(raw or {})
    for side, val in (raw.pop("setbacks", None) or {}).items():
        raw.setdefault(f"setback_{side}", val)
    out = {}
    for key, options in CHOICES.items():
        val = str(raw.get(key) or options[0]).strip().lower()
        if val not in options:
            raise ValueError(f"{key} must be one of {options}, got {val!r}")
        out[key] = val
    to_user = 1 / FT_TO_M if out["unit"] == "ft" else 1.0
    for key, (default, lo, hi) in NUMBERS.items():
        scale = to_user if key in LENGTHS else 1.0
        val = raw.get(key)
        val = default * scale if val in (None, "") else float(val)
        # small tolerance so round figures in feet are not rejected
        if not math.isfinite(val) or val < lo * scale - 0.05 or (hi is not None and val > hi):
            limit = f"at least {lo * scale:.2f}" + (f" and at most {hi}" if hi is not None else "")
            raise ValueError(f"{key} must be {limit}, got {val}")
        if key in INTEGERS:
            if val != int(val):
                raise ValueError(f"{key} must be a whole number, got {val}")
            val = int(val)
        out[key] = val
    if out["terrain"] == "flat":
        out["slope_angle_deg"] = 0.0
    for key, default in CHECKS.items():
        val = raw.get(key, default)
        out[key] = val.strip().lower() in ("true", "1", "yes", "on") if isinstance(val, str) else bool(val)
    out["location"] = str(raw.get("location") or "").strip()
    out["user_notes"] = str(raw.get("user_notes") or "").strip()
    return out


# ---------------------------------------------------------------- layout
def program(inp):
    """Return the room types wanted on each floor."""
    n = inp["floors"]
    floors = [[] for _ in range(n)]
    floors[0] += ["garage"] * inp["parking_spaces"]
    floors[0] += ["living_room"] * inp["living_rooms"] + ["kitchen"] * inp["kitchens"]
    if inp["dining_room"]:
        floors[0].append("dining")
    upper = list(range(1, n)) or [0]

    def emptiest(choices):
        return min(choices, key=lambda i: sum(ROOMS[t][2] for t in floors[i]))

    for i in range(inp["bedrooms"]):
        floors[emptiest(upper)].append("master_bedroom" if i == 0 else "bedroom")
    if inp["study_room"]:
        floors[emptiest(upper)].append("study")
    if inp["has_balcony"]:
        floors[-1].append("balcony")
    for _ in range(inp["bathrooms"]):
        def need(i):
            beds = sum("bedroom" in t for t in floors[i])
            return (beds + (i == 0)) / (1 + floors[i].count("bathroom"))
        floors[max(range(n), key=need)].append("bathroom")
    return floors


def split_columns(types, stair_depth, n_cols):
    """Largest rooms first, each into the currently shortest column."""
    cols = [[] for _ in range(n_cols)]
    used = [stair_depth] + [0.0] * (n_cols - 1)
    for t in sorted(types, key=lambda t: -ROOMS[t][2]):
        i = used.index(min(used))
        cols[i].append(t)
        used[i] += ROOMS[t][2]
    return cols


def stack(types, depth):
    """Divide a column's depth between its rooms: minimums first, then shares."""
    if not types:
        return [], False
    mins = sum(ROOMS[t][2] for t in types)
    weights = sum(ROOMS[t][3] for t in types)
    if mins > depth:
        sizes = [depth * ROOMS[t][2] / mins for t in types]
    else:
        sizes = [ROOMS[t][2] + (depth - mins) * ROOMS[t][3] / weights for t in types]
    v, out = 0.0, []
    for t, s in zip(types, sizes):
        out.append((t, v, v + s))
        v += s
    return out, mins > depth + 1e-9


def layout_local(inp, U, V, mirror, flip_public, flip_private, plan="central", ratio=0.5, zoned=False):
    """Rooms in local coords: u = left to right from the road, v = front to back."""
    floors = program(inp)
    corr = min(1.2, max(0.9, U * 0.12))
    if plan.startswith("open"):
        corr = 0.0
        left = U * ratio if U >= 4.2 else U
        spans = [(0.0, left), (left, U)] if U >= 4.2 else [(0.0, U)]
        hall = (left, left)
    elif plan != "side":
        left = (U - corr) * ratio
        spans, hall = [(0.0, left), (left + corr, U)], (left, left + corr)
    else:
        spans, hall = [(corr, U)], (0.0, corr)
    n_cols = len(spans)
    stair = min(3.0, V * 0.3) if inp["floors"] > 1 else 0.0
    rooms, tight = [], False
    for fi, types in enumerate(floors):
        start = 0.0
        if plan.endswith("hall") and fi == 0:
            types = list(types)
            bays = types.count("garage")
            start = 4.5 if bays else min(4.5, max(3.0, V * 0.25))
            types.remove("living_room")
            types = [t for t in types if t != "garage"]
            for i in range(bays):
                rooms.append({"type": "garage", "floor": 1, "u0": 3.0 * i, "u1": 3.0 * (i + 1),
                              "v0": 0.0, "v1": start, "col": None})
            rooms.append({"type": "living_room", "floor": 1, "u0": 3.0 * bays, "u1": U, "v0": 0.0,
                          "v1": start, "col": None, "hall": hall})
        cols = split_columns(types, stair, n_cols)
        day = [t for t in types if ROOMS[t][4] <= 4]
        night = [t for t in types if ROOMS[t][4] > 4]
        if zoned and n_cols == 2 and day and night:
            cols = [night, day]
        for ci, col in enumerate(cols):
            def order(t):
                k = ROOMS[t][4]
                if (flip_public and t in PUBLIC) or (flip_private and k >= 5):
                    k = {True: 4, False: 16}[t in PUBLIC] - k
                return k
            col.sort(key=order)
            u0, u1 = spans[ci]
            placed, squeezed = stack(col, V - start - (stair if ci == 0 else 0.0))
            placed = [(t, a + start, b + start) for t, a, b in placed]
            tight |= squeezed
            if ci == 0 and stair:
                placed.append(("staircase", V - stair, V))
            for t, v0, v1 in placed:
                rooms.append({"type": t, "floor": fi + 1, "u0": u0, "u1": u1,
                              "v0": v0, "v1": v1, "col": ci})
        if corr:
            rooms.append({"type": "corridor", "floor": fi + 1, "u0": hall[0], "u1": hall[1],
                          "v0": start, "v1": V, "col": None})
    if mirror:
        for r in rooms:
            r["u0"], r["u1"] = U - r["u1"], U - r["u0"]
            if "hall" in r:
                r["hall"] = (U - r["hall"][1], U - r["hall"][0])
    if plan.startswith("open"):
        connect_rooms(rooms, U, V)
    return rooms, tight


# --- Structural pillars & pillar-free opening placement ---
PILLAR_SIZE_M = 0.30
MAX_SPAN_M = 4.6
MIN_PILLAR_GAP_M = 1.1
OPENING_JAMB_M = 0.06
OPENING_GAP_M = 0.15
CORNER_NIB_M = 0.10

def _subtract_intervals(base_lo, base_hi, blocked):
    if base_hi <= base_lo:
        return []
    intervals = [(base_lo, base_hi)]
    for b0, b1 in blocked:
        nxt = []
        for a, b in intervals:
            if b1 <= a or b0 >= b:
                nxt.append((a, b))
            else:
                if a < b0:
                    nxt.append((a, b0))
                if b1 < b:
                    nxt.append((b1, b))
        intervals = nxt
    return [(a, b) for a, b in intervals if b - a > 1e-4]

def _clear_wall_spans(floor_pillars, along_u, fixed, lo, hi, extra_blocked=(), jamb=OPENING_JAMB_M):
    half = PILLAR_SIZE_M / 2.0
    blocked = []
    for p in floor_pillars:
        perp = abs(p["v"] - fixed) if along_u else abs(p["u"] - fixed)
        if perp < half + 0.08:
            pos = p["u"] if along_u else p["v"]
            b0, b1 = pos - half - jamb, pos + half + jamb
            if b1 > lo and b0 < hi:
                blocked.append((b0, b1))
    blocked.extend(extra_blocked)
    return _subtract_intervals(lo, hi, blocked)

def _choose_opening_segment(floor_pillars, along_u, fixed, lo, hi, desired_width,
                            prefer="corner_lo", min_width=0.55, extra_blocked=()):
    # Prefer full desired width with standard jamb (0.06 m), then tighter jamb (0.02 / 0.01 m).
    # Only fall back narrower than desired_width after checking tighter jambs, picking widest span.
    fallback = None
    for jamb in (OPENING_JAMB_M, 0.02, 0.01):
        spans = _clear_wall_spans(floor_pillars, along_u, fixed, lo, hi, extra_blocked=extra_blocked, jamb=jamb)
        if not spans:
            continue
        full = [s for s in spans if s[1] - s[0] >= desired_width - 1e-6]
        if full:
            candidates = full
            mid_wall = (lo + hi) / 2.0
            if prefer == "center":
                c0, c1 = max(candidates, key=lambda s: (round(s[1] - s[0], 3), -abs((s[0] + s[1]) / 2.0 - mid_wall)))
                w = min(desired_width, c1 - c0)
                s = (c0 + c1 - w) / 2.0
                return s, s + w, "center"
            if prefer == "corner_hi":
                c0, c1 = max(candidates, key=lambda s: s[1])
                span_len = c1 - c0
                w = min(desired_width, span_len)
                if span_len < w + 0.35:
                    return (c0 + c1 - w) / 2.0, (c0 + c1 + w) / 2.0, "center"
                nib = CORNER_NIB_M if (abs(c1 - hi) < 1e-4 and span_len >= w + CORNER_NIB_M) else 0.0
                end = c1 - nib
                return end - w, end, "corner"
            c0, c1 = min(candidates, key=lambda s: s[0])
            span_len = c1 - c0
            w = min(desired_width, span_len)
            if span_len < w + 0.35:
                return (c0 + c1 - w) / 2.0, (c0 + c1 + w) / 2.0, "center"
            nib = CORNER_NIB_M if (abs(c0 - lo) < 1e-4 and span_len >= w + CORNER_NIB_M) else 0.0
            start = c0 + nib
            return start, start + w, "corner"
        best_span = max(spans, key=lambda s: s[1] - s[0])
        if best_span[1] - best_span[0] >= 0.35:
            if fallback is None or (best_span[1] - best_span[0]) > (fallback[1] - fallback[0]) + 1e-4:
                fallback = best_span
    if fallback is not None:
        return fallback[0], fallback[1], "center"
    return None


def _preferred_door_mode(room_type, target_type, wall_len, door_w, is_main_entry=False):
    if is_main_entry and room_type in ("living_room", "corridor"):
        return "center"
    if room_type == "garage":
        return "center"
    if wall_len <= door_w + 0.50:
        return "center"
    if {room_type, target_type} <= {"living_room", "dining"} and target_type != "exterior":
        return "center"
    return "corner"

def _mode_key(p, q):
    return (round(p[0], 3), round(p[1], 3), round(q[0], 3), round(q[1], 3))

def check_opening_clearance(data):
    # Return list of any door/window vs pillar or door vs window overlaps.
    eps = 0.005
    problems = []
    pillars = data.get("pillars") or []
    for r in data["rooms"]:
        fl = r["floor"]
        fps = [p for p in pillars if fl in (p.get("floors") or [1])]
        wall_ops = {}
        for kind in ("doors", "windows"):
            for op in r.get(kind) or []:
                wall = op["wall"]
                wall_ops.setdefault(wall, []).append((op["offset"], op["offset"] + op["width"], op["id"]))
                if wall in ("south", "north"):
                    y = r["y"] if wall == "south" else r["y"] + r["height"]
                    x0, x1 = r["x"] + op["offset"], r["x"] + op["offset"] + op["width"]
                    seg = ("h", y, x0, x1)
                else:
                    x = r["x"] if wall == "west" else r["x"] + r["width"]
                    y0, y1 = r["y"] + op["offset"], r["y"] + op["offset"] + op["width"]
                    seg = ("v", x, y0, y1)
                for p in fps:
                    half = float(p.get("size", 0.3)) / 2.0
                    px0, px1 = p["x"] - half, p["x"] + half
                    py0, py1 = p["y"] - half, p["y"] + half
                    hit = (
                        (py0 + eps < seg[1] < py1 - eps and seg[3] > px0 + eps and seg[2] < px1 - eps)
                        if seg[0] == "h"
                        else (px0 + eps < seg[1] < px1 - eps and seg[3] > py0 + eps and seg[2] < py1 - eps)
                    )
                    if hit:
                        problems.append(f"{op['id']} hits {p['id']} (F{fl} {r['type']} {wall})")
        for wall, ops in wall_ops.items():
            ops.sort()
            for i in range(len(ops) - 1):
                if ops[i][1] > ops[i + 1][0] + eps:
                    problems.append(f"{ops[i][2]} overlaps {ops[i + 1][2]} on {r['id']} {wall}")
    return problems

def compute_pillars_local(local, U, V, n_floors):
    eps = 0.12
    floors_map = {}
    for r in local:
        floors_map.setdefault(r["floor"], []).append(r)

    def room_interior(f, u, v):
        for r in floors_map.get(f, ()):
            if r["u0"] + eps < u < r["u1"] - eps and r["v0"] + eps < v < r["v1"] - eps:
                return r
        return None

    def on_any_wall(f, u, v):
        for r in floors_map.get(f, ()):
            on_u = (abs(u - r["u0"]) <= eps or abs(u - r["u1"]) <= eps) and (r["v0"] - eps <= v <= r["v1"] + eps)
            on_v = (abs(v - r["v0"]) <= eps or abs(v - r["v1"]) <= eps) and (r["u0"] - eps <= u <= r["u1"] + eps)
            if on_u or on_v:
                return True
        return False

    def inside_garage_front(u, v):
        if v > 0.2:
            return False
        for r in floors_map.get(1, ()):
            if r["type"] == "garage" and r["v0"] < 0.1 and r["u0"] + 0.25 < u < r["u1"] - 0.25:
                return True
        return False

    pillars = {}

    def add(u, v, top_floor, kind, note="", priority=1, merge_dist=0.35):
        u = max(0.0, min(U, round(u, 3)))
        v = max(0.0, min(V, round(v, 3)))
        key = next(((pu, pv) for (pu, pv) in pillars if math.hypot(pu - u, pv - v) <= merge_dist), None)
        if key is None:
            pillars[(u, v)] = {
                "u": u, "v": v, "top_floor": top_floor,
                "kind": kind, "notes": [note] if note else [], "priority": priority,
            }
        else:
            p = pillars[key]
            p["top_floor"] = max(p["top_floor"], top_floor)
            if priority > p["priority"]:
                p["kind"] = kind
                p["priority"] = priority
            if note and note not in p["notes"]:
                p["notes"].append(note)

    for u in (0.0, U):
        for v in (0.0, V):
            add(u, v, n_floors, "corner", "Main corner column anchored from Floor 1", priority=4)

    if n_floors > 1:
        for f in range(n_floors, 1, -1):
            seen_pts = {(round(u, 3), round(v, 3))
                        for r in floors_map.get(f, ())
                        for u in (r["u0"], r["u1"]) for v in (r["v0"], r["v1"])}
            for u, v in sorted(seen_pts):
                inside = room_interior(f - 1, u, v)
                if inside is not None:
                    below_name = ROOMS[inside["type"]][0].lower()
                    add(u, v, f, "transfer",
                        f"Supports Floor {f} walls above Floor {f - 1} {below_name} (from Floor 1)",
                        priority=5)
                elif not on_any_wall(f - 1, u, v):
                    add(u, v, f, "transfer",
                        f"Supports Floor {f} wall over open space below (from Floor 1)",
                        priority=5)

    u_lines = {0.0, round(U, 3)}
    for r in local:
        if r["type"] in ("corridor", "staircase") or r.get("col") is not None:
            u_lines.add(round(r["u0"], 3))
            u_lines.add(round(r["u1"], 3))
    sorted_u = []
    for x in sorted(u_lines):
        if not sorted_u or x - sorted_u[-1] > 0.35:
            sorted_u.append(x)

    for u_line in sorted_u:
        for v_end in (0.0, V):
            if any(on_any_wall(f, u_line, v_end) for f in range(1, n_floors + 1)):
                in1 = room_interior(1, u_line, v_end)
                if in1 is not None and n_floors > 1:
                    if not inside_garage_front(u_line, v_end):
                        add(u_line, v_end, n_floors, "transfer",
                            f"Supports upper frame line above Floor 1 {ROOMS[in1['type']][0].lower()} (from Floor 1)",
                            priority=5)
                elif in1 is None and not inside_garage_front(u_line, v_end):
                    add(u_line, v_end, n_floors, "grid",
                        "Primary structural frame column from Floor 1", priority=3)

        wall_vs = sorted({round(v, 3) for r in local
                          if abs(r["u0"] - u_line) <= eps or abs(r["u1"] - u_line) <= eps
                          for v in (r["v0"], r["v1"])})
        while True:
            vs = sorted(p["v"] for p in pillars.values() if abs(p["u"] - u_line) <= 0.4)
            if len(vs) < 2:
                break
            span, va, vb = max((vs[i + 1] - vs[i], vs[i], vs[i + 1]) for i in range(len(vs) - 1))
            if span <= MAX_SPAN_M + 0.05:
                break
            mid = (va + vb) / 2
            cands = [v for v in wall_vs if va + MIN_PILLAR_GAP_M <= v <= vb - MIN_PILLAR_GAP_M]
            pick = min(cands, key=lambda v: (room_interior(1, u_line, v) is not None, abs(v - mid))) if cands else mid
            in1 = room_interior(1, u_line, pick)
            if in1 is not None:
                add(u_line, pick, n_floors, "transfer",
                    f"Intermediate support ({span:.1f} m span) through Floor 1 {ROOMS[in1['type']][0].lower()}",
                    priority=4)
            else:
                add(u_line, pick, n_floors, "grid",
                    f"Intermediate support (keeps span <= {MAX_SPAN_M:g} m)", priority=2)

    for r in floors_map.get(1, ()):
        if r["type"] == "garage" and r.get("col") is None:
            for u_g in (r["u0"], r["u1"]):
                if u_g <= 0.35 or u_g >= U - 0.35:
                    continue
                for v_g in (r["v0"], r["v1"]):
                    add(u_g, v_g, 1, "grid", "Supports parking bay divider wall", priority=2, merge_dist=0.65)

    for v_line in (0.0, V):
        while True:
            us = sorted(p["u"] for p in pillars.values() if abs(p["v"] - v_line) <= 0.4)
            if len(us) < 2:
                break
            span, ua, ub = max((us[i + 1] - us[i], us[i], us[i + 1]) for i in range(len(us) - 1))
            if span <= MAX_SPAN_M + 0.05:
                break
            mid = (ua + ub) / 2
            u_cands = [u for u in sorted_u if ua + MIN_PILLAR_GAP_M <= u <= ub - MIN_PILLAR_GAP_M and not inside_garage_front(u, v_line)]
            if not u_cands:
                u_cands = [u for u in sorted_u if ua + MIN_PILLAR_GAP_M <= u <= ub - MIN_PILLAR_GAP_M]
            pick = min(u_cands, key=lambda u: abs(u - mid)) if u_cands else mid
            if inside_garage_front(pick, v_line):
                break
            add(pick, v_line, n_floors, "grid",
                f"Exterior beam support (keeps span <= {MAX_SPAN_M:g} m)", priority=2)

    for r in floors_map.get(1, ()):
        if r["u1"] - r["u0"] > MAX_SPAN_M + 0.05 and r["type"] in ("living_room", "dining", "garage"):
            v_edge = r["v1"]
            us = sorted(p["u"] for p in pillars.values() if abs(p["v"] - v_edge) <= 0.4
                        and r["u0"] - 0.4 <= p["u"] <= r["u1"] + 0.4)
            if not us or us[0] > r["u0"] + 0.4:
                us = [r["u0"]] + us
            if us[-1] < r["u1"] - 0.4:
                us = us + [r["u1"]]
            for i in range(len(us) - 1):
                if us[i + 1] - us[i] > MAX_SPAN_M + 0.05:
                    mid = (us[i] + us[i + 1]) / 2
                    u_cands = [u for u in sorted_u if us[i] + MIN_PILLAR_GAP_M <= u <= us[i + 1] - MIN_PILLAR_GAP_M]
                    pick = min(u_cands, key=lambda u: abs(u - mid)) if u_cands else mid
                    add(pick, v_edge, n_floors, "transfer" if n_floors > 1 else "grid",
                        f"Supports wide {ROOMS[r['type']][0].lower()} beam (> {MAX_SPAN_M:g} m span)",
                        priority=4)

    out = sorted(pillars.values(), key=lambda p: (round(p["v"], 2), round(p["u"], 2)))
    pruned = []
    for p in out:
        if p["kind"] == "grid" and any(
            q["kind"] in ("transfer", "corner") and math.hypot(p["u"] - q["u"], p["v"] - q["v"]) < 0.85
            for q in out if q is not p
        ):
            continue
        pruned.append(p)

    for p in pruned:
        in1 = room_interior(1, p["u"], p["v"])
        p["inside_ground_room"] = in1["type"] if in1 else None
        p["floors"] = list(range(1, p["top_floor"] + 1))
        p["grounded"] = True
        p["reason"] = p["notes"][0] if p["notes"] else "Structural column"
    return pruned


def connect_rooms(rooms, U, V, pillars_local=()):
    cost = {"living_room": 1, "dining": 1, "staircase": 1, "kitchen": 3, "study": 6,
            "bedroom": 20, "master_bedroom": 20}

    def shared(a, b):
        for axis, other in (("u", "v"), ("v", "u")):
            lo, hi = max(a[other + "0"], b[other + "0"]), min(a[other + "1"], b[other + "1"])
            for mine, theirs in (("0", "1"), ("1", "0")):
                edge = a[axis + mine]
                if abs(edge - b[axis + theirs]) < 1e-6 and hi - lo >= 0.7:
                    return ((edge, lo), (edge, hi)) if axis == "u" else ((lo, edge), (hi, edge))
        return None

    def door(room, p, q, width, target_type="interior", is_main_entry=False, peer=None):
        along_u = abs(p[1] - q[1]) < 1e-6
        fixed = p[1] if along_u else p[0]
        lo, hi = sorted((p[0], q[0]) if along_u else (p[1], q[1]))
        fp = [pl for pl in pillars_local if room["floor"] <= pl["top_floor"]]
        mode = _preferred_door_mode(room["type"], target_type, hi - lo, width, is_main_entry=is_main_entry)
        prefer = "center" if mode == "center" else "corner_lo"
        extra_blk = []
        for check_r in ([room, peer] if peer is not None else [room]):
            for _, ep, eq, _, _ in check_r.get("extra", []):
                e_along = abs(ep[1] - eq[1]) < 1e-6
                efixed = ep[1] if e_along else ep[0]
                if e_along == along_u and abs(efixed - fixed) < 1e-4:
                    elo, ehi = sorted((ep[0], eq[0]) if e_along else (ep[1], eq[1]))
                    extra_blk.append((elo - OPENING_GAP_M, ehi + OPENING_GAP_M))
        seg = _choose_opening_segment(fp, along_u, fixed, lo, hi, width, prefer=prefer,
                                      min_width=0.55, extra_blocked=extra_blk)
        if not seg:
            return
        s0, s1, actual_mode = seg
        pt0, pt1 = ((s0, fixed), (s1, fixed)) if along_u else ((fixed, s0), (fixed, s1))
        room.setdefault("extra", []).append(("door", pt0, pt1, 2.1, 0.0))
        room.setdefault("_door_modes", {})[_mode_key(pt0, pt1)] = actual_mode

    for floor in sorted({r["floor"] for r in rooms}):
        here = [r for r in rooms if r["floor"] == floor]
        for r in here:
            r["open"] = True
            r.pop("extra", None)
            r.pop("_door_modes", None)
            r.pop("to", None)
            r.pop("through", None)
        usable = [r for r in here if r["type"] != "garage"]
        if not usable:
            continue
        rank = ["living_room", "dining", "kitchen"] if floor == 1 else ["staircase"]
        root = min(usable, key=lambda r: (rank.index(r["type"]) if r["type"] in rank else 9, r["v0"]))
        if floor == 1:
            if root["v0"] < 1e-6:
                door(root, (root["u0"], 0.0), (root["u1"], 0.0), 1.1, "exterior", is_main_entry=True)
            else:
                edge = 0.0 if root["u0"] < 1e-6 else U
                door(root, (edge, root["v0"]), (edge, root["v1"]), 1.1, "exterior", is_main_entry=True)
        root["to"] = "exterior" if floor == 1 else "staircase"
        best = {id(root): 0}
        queue, done = [(0, 0, root, None, None)], set()
        n = 0
        while queue:
            queue.sort(key=lambda x: x[:2])
            total, _, room, parent, wall = queue.pop(0)
            if id(room) in done:
                continue
            done.add(id(room))
            if parent:
                door(room, *wall, 0.75 if room["type"] == "bathroom" else 0.9, parent["type"], peer=parent)
                room["to"] = parent["type"]
                ensuite = room["type"] in ("bathroom", "balcony") and "bedroom" in parent["type"]
                room["through"] = parent is not root and cost.get(parent["type"], 100) >= 20 and not ensuite
            for nxt in usable:
                wall_ = None if id(nxt) in done else shared(nxt, room)
                new = total + cost.get(room["type"], 100)
                if wall_ and new < best.get(id(nxt), 1e9):
                    best[id(nxt)] = new
                    n += 1
                    queue.append((new, n, nxt, room, wall_))



def envelope(inp):
    """Buildable rectangle (x0, y0, x1, y1) in metres."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    f, r, le, ri = (inp[f"setback_{s}"] * k for s in ("front", "rear", "left", "right"))
    sides = {  # west, south, east, north
        "south": (le, f, ri, r), "north": (ri, r, le, f),
        "east": (r, le, f, ri), "west": (f, ri, r, le),
    }[inp["facing"]]
    W, L = inp["plot_width"] * k, inp["plot_length"] * k
    box = (sides[0], sides[1], W - sides[2], L - sides[3])
    if box[2] - box[0] < 3 or box[3] - box[1] < 3:
        raise ValueError("Setbacks leave less than 3 × 3 m to build on. Reduce them or enlarge the plot.")
    return box


def to_world(facing, box, u, v):
    x0, y0, x1, y1 = box
    return {"south": (x0 + u, y0 + v), "north": (x1 - u, y1 - v),
            "east": (x1 - v, y0 + u), "west": (x0 + v, y1 - u)}[facing]


def openings(r, inp, U, V, k, floor_pillars=(), extra_openings=()):
    out = []
    u0, u1, v0, v1, t = r["u0"], r["u1"], r["v0"], r["v1"], r["type"]
    wall_h = inp["wall_height"] * k
    door_h = min(2.1, wall_h - 0.2)
    blocked_by_side = {"front": [], "back": [], "left": [], "right": []}
    for _, ep, eq, _, _ in extra_openings:
        if abs(ep[1] - eq[1]) < 1e-6:
            side_ = "front" if abs(ep[1] - v0) < abs(ep[1] - v1) else "back"
            lo_, hi_ = sorted((ep[0], eq[0]))
        else:
            side_ = "left" if abs(ep[0] - u0) < abs(ep[0] - u1) else "right"
            lo_, hi_ = sorted((ep[1], eq[1]))
        blocked_by_side[side_].append((lo_ - OPENING_GAP_M, hi_ + OPENING_GAP_M))

    def add(kind, side, width, height, sill=0.0, prefer="auto", range_override=None, is_main_entry=False):
        along_u = side in ("front", "back")
        a, b = range_override if range_override is not None else ((u0, u1) if along_u else (v0, v1))
        fixed = {"front": v0, "back": v1, "left": u0, "right": u1}[side]
        span_len = b - a
        if kind == "door":
            des_w = min(width, span_len * 0.92)
            if prefer == "auto":
                is_ext = side in ("front", "back") and (v0 < 1e-6 or v1 > V - 1e-6)
                mode = _preferred_door_mode(t, "exterior" if is_ext else "corridor", span_len, des_w, is_main_entry=is_main_entry)
                prefer = "center" if mode == "center" else "corner_lo"
            min_w = 0.55 if t != "garage" else 2.2
        else:
            des_w = min(width, span_len * 0.8)
            prefer = "center"
            min_w = 0.45
        seg = _choose_opening_segment(
            floor_pillars, along_u, fixed, a, b, des_w,
            prefer=prefer, min_width=min_w, extra_blocked=blocked_by_side[side]
        )
        if not seg:
            return
        s0, s1, actual_mode = seg
        blocked_by_side[side].append((s0 - OPENING_GAP_M, s1 + OPENING_GAP_M))
        p, q = ((s0, fixed), (s1, fixed)) if along_u else ((fixed, s0), (fixed, s1))
        out.append((kind, p, q, height, sill))
        if kind == "door":
            r.setdefault("_door_modes", {})[_mode_key(p, q)] = actual_mode

    if t == "corridor":
        if r["floor"] == 1 and v0 < 1e-6:
            add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        return out
    if t == "garage":
        if v0 < 1e-6:
            add("door", "front", 2.6, door_h, prefer="center")
        return out
    if "hall" in r:
        add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        add("door", "back", 0.9, door_h, prefer="center", range_override=(r["hall"][0], r["hall"][1]))
        for side, edge in (("left", u0 < 1e-6), ("right", u1 > U - 1e-6)):
            if edge:
                add("window", side, 1.8, min(1.2, wall_h - 0.9), 0.9, prefer="center")
        return out

    inner = "right" if (u0 < 1e-6 and u1 < U - 1e-6) else "left"
    if not r.get("open"):
        add("door", inner, 0.75 if t == "bathroom" else 0.9, door_h, prefer="auto")
    if t == "balcony":
        return out

    width = {"bathroom": 0.6, "staircase": 1.0}.get(t, 1.5)
    width *= {"modern": 1.15, "traditional": 1.0, "minimalist": 0.95, "tropical": 1.25}[inp["architectural_style"]]
    outer = []
    if u0 < 1e-6:
        outer.append("left")
    if u1 > U - 1e-6:
        outer.append("right")
    if v0 < 1e-6:
        outer.append("front")
    if v1 > V - 1e-6:
        outer.append("back")
    for side in outer:
        a = to_world(inp["facing"], (0, 0, U, V), 0, 0)
        d = {"left": (-1, 0), "right": (1, 0), "front": (0, -1), "back": (0, 1)}[side]
        b = to_world(inp["facing"], (0, 0, U, V), *d)
        compass = {(1, 0): "east", (-1, 0): "west", (0, 1): "north", (0, -1): "south"}[
            (round(b[0] - a[0]), round(b[1] - a[1]))]
        factor = 1.0
        if inp["weather"] == "hot" and compass == "west":
            factor = 0.65
        elif inp["weather"] == "cold":
            factor = {"south": 1.25, "north": 0.7}.get(compass, 1.0)
        elif inp["weather"] == "humid":
            factor = 1.15
        sill = 1.5 if t == "bathroom" else 0.9
        add("window", side, width * factor, min(0.6 if t == "bathroom" else 1.2, wall_h - sill), sill, prefer="center")
    return out



def climate_notes(inp):
    notes = {
        "hot": "Hot: west windows are narrowed; add external shading and roof insulation.",
        "humid": "Humid: windows are widened; keep opposite openings clear for cross-ventilation.",
        "cold": "Cold: south windows are widened and north windows narrowed (northern hemisphere).",
        "rainy": "Rainy: add window overhangs, roof drainage and a raised plinth.",
    }
    return [notes[inp["weather"]]]


def build_design(inp, box, U, V, local, tight):
    """Turn one local layout into output rooms, warnings and summary."""
    unit = inp["unit"]
    k = FT_TO_M if unit == "ft" else 1.0
    ns = inp["facing"] in ("north", "south")

    def q(metres):
        return round(metres / k, 3)

    rooms, counts, small = [], {}, []
    pillars_local = compute_pillars_local(local, U, V, inp["floors"])
    if any(r.get("open") for r in local):
        connect_rooms(local, U, V, pillars_local)
    local.sort(key=lambda r: (r["floor"], r["v0"], r["u0"]))
    for n, r in enumerate(local, 1):
        t = r["type"]
        counts[t] = counts.get(t, 0) + 1
        a = to_world(inp["facing"], box, r["u0"], r["v0"])
        b = to_world(inp["facing"], box, r["u1"], r["v1"])
        x0, x1 = sorted((q(a[0]), q(b[0])))
        y0, y1 = sorted((q(a[1]), q(b[1])))
        label = ROOMS[t][0]
        if t not in ("corridor", "staircase", "master_bedroom", "dining", "study", "balcony"):
            label += f" {counts[t]}"
        room = {"id": f"R{n:02d}", "type": t, "label": label, "floor": r["floor"],
                "x": x0, "y": y0, "width": round(x1 - x0, 3), "height": round(y1 - y0, 3),
                "doors": [], "windows": []}
        room["area"] = round(room["width"] * room["height"], 2)
        fp = [pl for pl in pillars_local if r["floor"] <= pl["top_floor"]]
        extra_ops = r.get("extra", [])
        for kind, p, s, height, sill in openings(r, inp, U, V, k, floor_pillars=fp, extra_openings=extra_ops) + extra_ops:
            _placement = r.get("_door_modes", {}).get(_mode_key(p, s)) if kind == "door" else None
            outside = any(abs(p[i] - s[i]) < 1e-6 and min(abs(p[i]), abs(p[i] - size)) < 1e-6
                          for i, size in ((0, U), (1, V)))
            p, s = to_world(inp["facing"], box, *p), to_world(inp["facing"], box, *s)
            horizontal = abs(p[1] - s[1]) < 1e-6
            axis = 0 if horizontal else 1
            fixed = q(p[1 - axis])
            if horizontal:
                wall = "south" if abs(fixed - y0) < abs(fixed - y1) else "north"
            else:
                wall = "west" if abs(fixed - x0) < abs(fixed - x1) else "east"
            start, end = sorted((q(p[axis]), q(s[axis])))
            items = room[kind + "s"]
            item = {"id": f"{room['id']}-{kind[0].upper()}{len(items) + 1}", "wall": wall,
                    "offset": round(start - (x0 if horizontal else y0), 3),
                    "width": round(end - start, 3), "height": q(height)}
            if kind == "door":
                item["connects_to"] = "exterior" if t in ("corridor", "garage") or ("hall" in r and wall == {
                    "south": "south", "north": "north", "east": "east", "west": "west"}[inp["facing"]]) else "corridor"
            else:
                item["sill_height"] = q(sill)
                item["shading_overhang"] = q({"rainy": 0.9, "humid": 0.75, "cold": 0.35, "hot": 0.8}[inp["weather"]])
            if kind == "door" and _placement:
                item["placement"] = _placement
            if kind == "door" and r.get("open") and t != "garage":
                item["connects_to"] = "exterior" if outside else r.get("to", "exterior")
            items.append(item)
        short, long_ = sorted((r["u1"] - r["u0"], r["v1"] - r["v0"]))
        need = {"garage": (2.4, 4.5), "bathroom": (1.2, 1.8), "balcony": (1.0, 2.0),
                "corridor": (0.9, 3.0)}.get(t, (2.1, 2.4))
        if short < need[0] - 0.01 or long_ < need[1] - 0.01:
            small.append(label)
        rooms.append(room)

    warnings = []
    if tight:
        warnings.append("The requested rooms do not fit at comfortable sizes, so some were shrunk. "
                        "Add a floor, enlarge the plot or remove rooms.")
    if small:
        warnings.append("Below practical minimum size: " + ", ".join(small) + ".")
    if inp["parking_spaces"] and any(r["type"] == "garage" and not r["doors"] for r in rooms):
        warnings.append("Some parking spaces are tandem (one behind another).")
    for f in range(1, inp["floors"] + 1):
        if all(r["type"] in ("corridor", "staircase") for r in rooms if r["floor"] == f):
            warnings.append(f"Floor {f} has no rooms: there are more floors than the rooms need.")
    if inp["terrain"] == "sloped":
        depth = inp["plot_length"] if ns else inp["plot_width"]
        rise = depth * math.tan(math.radians(inp["slope_angle_deg"]))
        warnings.append(f"A {inp['slope_angle_deg']:g}° slope is about {rise:.1f} {unit} of level change "
                        "front to back; the plan is drawn flat and needs a site-specific foundation design.")
    if inp["vastu_preference"]:
        x_mid, y_mid = (box[0] + box[2]) / 2 / k, (box[1] + box[3]) / 2 / k
        for t, east, name in (("kitchen", True, "south-east"), ("master_bedroom", False, "south-west")):
            hits = [r for r in rooms if r["type"] == t]
            if not any((r["x"] + r["width"] / 2 > x_mid) == east and r["y"] + r["height"] / 2 < y_mid for r in hits):
                warnings.append(f"Vastu: could not place the {ROOMS[t][0].lower()} in the {name}.")
    if inp["user_notes"]:
        warnings.append("User notes are saved but not yet applied to the layout.")

    summary = {key: inp[key] for key in ("unit", "plot_width", "plot_length", "facing", "location",
                                         "terrain", "slope_angle_deg", "weather", "architectural_style",
                                         "floors", "wall_height")}
    sloped = inp["terrain"] == "sloped"
    bw, bl = (box[2] - box[0]) / k, (box[3] - box[1]) / k
    notes = climate_notes(inp)
    if sloped:
        notes.append("Step the foundation along the slope and add perimeter drainage.")
    roof = {"rainy": "Pitched Gable Roof (30 deg slope)", "humid": "Ventilated Sloped Roof",
            "cold": "Insulated Steep Roof", "hot": "Flat Cool Roof with Parapet & Insulation"}
    summary.update(
        location=inp["location"] or "Unspecified",
        plot_area=round(inp["plot_width"] * inp["plot_length"], 2),
        buildable_width=round(bw, 2), buildable_length=round(bl, 2),
        buildable_area=round(bw * bl, 2),
        total_built_area=round(sum(r["area"] for r in rooms), 2),
        floor_height=inp["wall_height"], vastu_preference=inp["vastu_preference"],
        foundation_type="Stepped Plinth & Retaining Wall" if sloped else "Reinforced Concrete Slab-on-Grade",
        roof_type=roof[inp["weather"]], climate_recommendations=notes, warnings=warnings)
    floor_area = summary["total_built_area"]
    through = sum(r.get("through", False) for r in local)
    if through:
        warnings.append("No corridor: some rooms are reached through a bedroom or bathroom.")
    unreachable = [r for r in local if r.get("open") and r["type"] != "garage" and "to" not in r]
    if unreachable:
        warnings.append("No corridor: not every room could be given a door.")
    plot_area = summary["plot_area"]
    hall = sum(r["area"] for r in rooms if r["type"] == "corridor")
    living = [r for r in rooms if r["type"] in ("living_room", "dining", "kitchen", "study", "bedroom", "master_bedroom")]
    glass = sum(w["width"] * w["height"] for r in living for w in r["windows"])
    shapes = [max(r["width"], r["height"]) / max(min(r["width"], r["height"]), 0.01) for r in living]
    summary.update(
        ground_coverage_pct=round(100 * sum(r["area"] for r in rooms if r["floor"] == 1) / plot_area, 1),
        floor_area_ratio=round(floor_area / plot_area, 2),
        circulation_pct=round(100 * hall / floor_area, 1),
        daylight_pct=round(100 * glass / max(sum(r["area"] for r in living), 0.01), 1))

    dark = sum(not r["windows"] for r in living)
    pairs = [(a, b) for a in rooms for b in rooms
             if a["type"] == "kitchen" and b["type"] == "dining" and a["floor"] == b["floor"]]
    near = not pairs or any(math.dist((a["x"] + a["width"] / 2, a["y"] + a["height"] / 2),
                                      (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)) * k <= 4 for a, b in pairs)
    score = (100 - 8 * through - 40 * bool(unreachable) - 25 * tight - 4 * len(small) - 6 * dark
             - 8 * sum(max(0, s - 1.6) for s in shapes) / max(len(shapes), 1)
             - 0.4 * max(0, summary["circulation_pct"] - 10) - (0 if near else 6)
             - 8 * sum(w.startswith("Vastu") for w in warnings))
    pillars = []
    for idx, p in enumerate(pillars_local, 1):
        wx, wy = to_world(inp["facing"], box, p["u"], p["v"])
        pillars.append({
            "id": f"P{idx:02d}", "x": q(wx), "y": q(wy), "size": q(PILLAR_SIZE_M),
            "kind": p["kind"], "floors": p["floors"], "top_floor": p["top_floor"],
            "grounded": True, "inside_ground_room": p["inside_ground_room"], "reason": p["reason"],
        })
    summary["pillar_count"] = len(pillars)
    summary["transfer_pillar_count"] = sum(1 for p in pillars if p["kind"] == "transfer")
    return {"score": max(0, round(score)), "summary": summary, "rooms": rooms, "pillars": pillars}


def difference(a, b):
    """0 to 1: how differently two designs arrange rooms (mirror images count as equal)."""
    (plan_a, x), (plan_b, y) = a["sig"], b["sig"]
    if plan_a != plan_b:
        return 1.0
    swapped = {(f, t, None if c is None else 1 - c, v) for f, t, c, v in y}
    return 1 - max(len(x & y), len(x & swapped)) / max(len(x), len(y), 1)


def ranked_designs(inp):
    """All distinct designs, best first. The order is the same on every call."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    box = envelope(inp)
    ns = inp["facing"] in ("north", "south")
    U = box[2] - box[0] if ns else box[3] - box[1]
    V = box[3] - box[1] if ns else box[2] - box[0]
    corr = min(1.2, max(0.9, U * 0.12))
    plans = []
    for ratio in (0.5, 0.38, 0.62):
        if (U - corr) * min(ratio, 1 - ratio) >= 2.1:
            plans += [("Central corridor" if ratio == 0.5 else "Wide and narrow wings", "central", ratio, False),
                      ("Day and night wings", "central", ratio, True)]
    bays = inp["parking_spaces"]
    if (U - corr) / 2 >= max(2.1, 3.0 * bays) and U - 3.0 * bays >= 3.5 and V >= 9:
        plans.append(("Wide front living room", "hall", 0.5, False))
    if U - corr <= 8 or not plans:
        plans.append(("Side corridor", "side", 0.5, False))

    small_plot = (inp["plot_width"] * k <= NO_CORRIDOR_MAX_WIDTH_M + 0.01
                  and inp["plot_length"] * k <= NO_CORRIDOR_MAX_LENGTH_M + 0.01)
    if small_plot:
        plans += [(name, "open", ratio, zoned) for name, ratio, zoned in (
            ("No corridor, equal halves", 0.5, False), ("No corridor, wide and narrow", 0.6, False),
            ("No corridor, day and night", 0.45, True), ("No corridor, narrow and wide", 0.4, False),
            ("No corridor, uneven halves", 0.56, False), ("No corridor, wide living side", 0.65, True))]
        if U - 3.0 * bays >= 3.5 and V >= 7:
            plans.append(("No corridor, front living room", "openhall", 0.5, False))

    pool, flags = [], (False, True)
    for name, plan, ratio, zoned in plans:
        for mirror in flags:
            for a in flags:
                for b in flags:
                    local, tight = layout_local(inp, U, V, mirror, a, b, plan, ratio, zoned)
                    design = build_design(inp, box, U, V, local, tight)
                    design["name"] = name
                    sig = {(r["floor"], r["type"], r["col"], round(r["v0"] / (1.0 if r["col"] is not None else 9)))
                           for r in local if r["type"] not in ("corridor", "staircase")}
                    design["sig"] = (plan, sig)
                    design["open"] = plan.startswith("open")
                    pool.append(design)

    chosen = []
    if small_plot:  # the first three must have no corridor
        opened = [d for d in pool if d["open"]]
        for threshold in (0.35, 0.2, 0.01, 0.0):
            while len(chosen) < 3:
                fresh = [d for d in opened if all(d["rooms"] != c["rooms"] and difference(d, c) >= threshold
                                                  for c in chosen)]
                if not fresh:
                    break
                chosen.append(max(fresh, key=lambda d: d["score"]))
        if len(chosen) < 3:
            pool = []  # show fewer designs rather than fill up with corridor plans
    for threshold in (0.35, 0.2, 0.01):  # very different first, then closer variants
        while len(chosen) < 15:
            fresh = [d for d in pool if all(difference(d, c) >= threshold for c in chosen)]
            if not fresh:
                break
            used = [c["sig"][0] for c in chosen]
            chosen.append(max(fresh, key=lambda d: d["score"] - 10 * used.count(d["sig"][0])))
    for d in chosen:
        del d["sig"], d["open"]
    return chosen


def generate_layout(raw_inputs, offset=0, count=3):
    """Return `count` designs starting at `offset`; the first is also at top level."""
    inp = read_inputs(raw_inputs)
    designs = ranked_designs(inp)
    options = designs[offset:offset + count]
    result = {"input": inp, "options": options, "has_more": offset + count < len(designs)}
    if options:
        result.update(summary=options[0]["summary"], rooms=options[0]["rooms"])
    return result




# ---------------------------------------------------------------- validation
def validate_layout(data):
    """Compare the rooms with the inputs. An empty list means they match."""
    inp = read_inputs(data.get("input") or data)
    rooms = data.get("rooms") or []
    problems = []

    def count(*types):
        return sum(r.get("type") in types for r in rooms)

    for name, got, want in (
        ("bedrooms", count("bedroom", "master_bedroom"), inp["bedrooms"]),
        ("bathrooms", count("bathroom"), inp["bathrooms"]),
        ("living rooms", count("living_room"), inp["living_rooms"]),
        ("kitchens", count("kitchen"), inp["kitchens"]),
        ("parking spaces", count("garage"), inp["parking_spaces"]),
        ("dining rooms", count("dining"), int(inp["dining_room"])),
        ("balconies", count("balcony"), int(inp["has_balcony"])),
        ("study rooms", count("study"), int(inp["study_room"])),
        ("floors", len({r.get("floor", 1) for r in rooms}), inp["floors"]),
    ):
        if got != want:
            problems.append(f"{name}: asked for {want}, layout has {got}")
    eps = 0.02
    for i, a in enumerate(rooms):
        if (a["x"] < -eps or a["y"] < -eps or a["x"] + a["width"] > inp["plot_width"] + eps
                or a["y"] + a["height"] > inp["plot_length"] + eps):
            problems.append(f"{a.get('id')} is outside the plot")
        for b in rooms[i + 1:]:
            if (a.get("floor", 1) == b.get("floor", 1)
                    and min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]) > eps
                    and min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]) > eps):
                problems.append(f"{a.get('id')} overlaps {b.get('id')}")
    return problems


# ---------------------------------------------------------------- drawing
def opening_points(r, o):
    """World coords of an opening's two ends, and the direction into the room."""
    x, y, w, h, off, wid = r["x"], r["y"], r["width"], r["height"], o["offset"], o["width"]
    return {
        "south": ((x + off, y), (x + off + wid, y), (0, 1)),
        "north": ((x + off, y + h), (x + off + wid, y + h), (0, -1)),
        "west": ((x, y + off), (x, y + off + wid), (1, 0)),
        "east": ((x + w, y + off), (x + w, y + off + wid), (-1, 0)),
    }[o["wall"]]


def build_floor_svg(data, floor):
    inp, unit = data["input"], data["input"]["unit"]
    pw, pl = inp["plot_width"], inp["plot_length"]
    rooms = [r for r in data["rooms"] if r["floor"] == floor]
    floor_pillars = [p for p in (data.get("pillars") or []) if floor in (p.get("floors") or [1])]
    scale = 640 / max(pw, pl)
    left, top = 60, 100
    side_x = left + pw * scale + 40
    k = FT_TO_M if unit == "ft" else 1.0

    def pt(x, y):
        return left + x * scale, top + (pl - y) * scale

    def text(x, y, s, size=11, anchor="start", weight=400):
        return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:.1f}" text-anchor="{anchor}" '
                f'font-weight="{weight}" fill="#0f172a">{html.escape(str(s))}</text>')

    def line(a, b, color, width, dash=""):
        return (f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" '
                f'stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def rect(x, y, w, h, fill, stroke="#1e293b", width=2, dash=""):
        px, py = pt(x, y + h)
        return (f'<rect x="{px:.1f}" y="{py:.1f}" width="{w * scale:.1f}" height="{h * scale:.1f}" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    info = [
        f"Plot: {pw:g} × {pl:g} {unit}, facing {inp['facing']}",
        f"Location: {inp['location'] or 'not given'}",
        f"Terrain: {inp['terrain']} ({inp['slope_angle_deg']:g}°), climate: {inp['weather']}",
        f"Style: {inp['architectural_style']}, wall height {inp['wall_height']:g} {unit}",
        f"Setbacks F/R/L/R: {inp['setback_front']:g} / {inp['setback_rear']:g} / "
        f"{inp['setback_left']:g} / {inp['setback_right']:g} {unit}",
    ]
    tr_count = sum(1 for p in floor_pillars if p.get("kind") == "transfer")
    if floor_pillars:
        info.append(f"Pillars on floor: {len(floor_pillars)} ({tr_count} transfer, grounded from Floor 1)")
    legend_h = 24 if floor_pillars else 0
    table_y = top + 40 + len(info) * 17 + legend_h
    width = int(side_x + 470)
    height = int(max(top + pl * scale + 70, table_y + len(rooms) * 18 + 60))
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
         f'viewBox="0 0 {width} {height}" font-family="Arial, sans-serif">',
         f'<rect width="{width}" height="{height}" fill="#f8fafc"/>',
         text(left, 34, f"Pyxelplot: Floor {floor} of {inp['floors']}", 20, weight=700),
         text(left, 56, f"All dimensions in {unit}. Dashed line is the plot boundary. North is up.", 12),
         rect(0, 0, pw, pl, "#ffffff", "#0f172a", 1.5, "8,5")]

    step = next((n for n in (1, 2, 5, 10, 20, 50, 100) if max(pw, pl) / n <= 16), 200)
    for i in range(int(pw // step) + 1):
        x = i * step
        s.append(line(pt(x, 0), pt(x, pl), "#e2e8f0", 1))
        s.append(text(pt(x, 0)[0], pt(x, 0)[1] + 18, f"{x:g}", anchor="middle"))
    for i in range(int(pl // step) + 1):
        y = i * step
        s.append(line(pt(0, y), pt(pw, y), "#e2e8f0", 1))
        s.append(text(left - 8, pt(0, y)[1] + 4, f"{y:g}", anchor="end"))

    for r in rooms:
        fill = ROOMS.get(r["type"], ("", "#f1f5f9"))[1]
        s.append(rect(r["x"], r["y"], r["width"], r["height"], fill))
    for r in rooms:
        for d in r["doors"]:
            a, b, n = opening_points(r, d)
            h, e = pt(*a), pt(*b)
            s.append(line(h, e, "#ffffff", 4))
            if d["width"] * k > 1.5:  # garage door: no swing
                s.append(line(h, e, "#b45309", 2, "6,4"))
                continue
            tip = pt(a[0] + n[0] * d["width"], a[1] + n[1] * d["width"])
            rad = d["width"] * scale
            sweep = int((e[0] - h[0]) * (tip[1] - h[1]) - (e[1] - h[1]) * (tip[0] - h[0]) > 0)
            s.append(line(h, tip, "#b45309", 1.6))
            s.append(f'<path d="M {e[0]:.1f} {e[1]:.1f} A {rad:.1f} {rad:.1f} 0 0 {sweep} '
                     f'{tip[0]:.1f} {tip[1]:.1f}" fill="none" stroke="#b45309" stroke-dasharray="3,2"/>')
        for w in r["windows"]:
            a, b, _ = opening_points(r, w)
            s.append(line(pt(*a), pt(*b), "#0284c7", 5))
    for p in floor_pillars:
        sz = float(p.get("size", PILLAR_SIZE_M / k))
        px0, py0 = p["x"] - sz / 2.0, p["y"] - sz / 2.0
        is_tr = p.get("kind") == "transfer"
        p_fill = "#dc2626" if is_tr else "#1e293b"
        p_stroke = "#7f1d1d" if is_tr else "#0f172a"
        s.append(rect(px0, py0, sz, sz, p_fill, p_stroke, 1.2))
        if is_tr:
            s.append(line(pt(px0, py0), pt(px0 + sz, py0 + sz), "#fef2f2", 1.0))
            s.append(line(pt(px0, py0 + sz), pt(px0 + sz, py0), "#fef2f2", 1.0))
    for r in rooms:
        cx, cy = pt(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
        w_px, h_px = r["width"] * scale, r["height"] * scale
        if r["type"] != "corridor" and w_px >= 60 and h_px >= 36:
            size = max(7.5, min(12, w_px / 11))
            s.append(text(cx, cy - 3, r["label"], size, "middle", 700))
            s.append(text(cx, cy + 11, f"{r['width']:.1f} × {r['height']:.1f} {unit}", size - 1, "middle"))
        else:
            s.append(text(cx, cy + 3, r["id"], 9, "middle"))

    for i, row in enumerate(info):
        s.append(text(side_x, top + 12 + i * 17, row, 12))
    if floor_pillars:
        ly = top + 12 + len(info) * 17 + 4
        s.append(f'<rect x="{side_x:.1f}" y="{ly - 9:.1f}" width="10" height="10" fill="#1e293b" stroke="#0f172a" stroke-width="1"/>')
        s.append(text(side_x + 15, ly, "Column (corner/grid)", 10.5))
        s.append(f'<rect x="{side_x + 135:.1f}" y="{ly - 9:.1f}" width="10" height="10" fill="#dc2626" stroke="#7f1d1d" stroke-width="1"/>')
        s.append(f'<line x1="{side_x + 135:.1f}" y1="{ly - 9:.1f}" x2="{side_x + 145:.1f}" y2="{ly + 1:.1f}" stroke="#fef2f2" stroke-width="1"/>')
        s.append(f'<line x1="{side_x + 135:.1f}" y1="{ly + 1:.1f}" x2="{side_x + 145:.1f}" y2="{ly - 9:.1f}" stroke="#fef2f2" stroke-width="1"/>')
        s.append(text(side_x + 150, ly, "Transfer pillar (supports upper floor)", 10.5))
    cols = (0, 36, 150, 200, 250, 305, 360, 415, 445)
    heads = ("ID", "Room", "X", "Y", "Width", "Height", "Area", "Doors", "Win")
    s += [text(side_x + c, table_y, h, weight=700) for c, h in zip(cols, heads)]
    for i, r in enumerate(rooms, 1):
        vals = (r["id"], r["label"], f"{r['x']:.2f}", f"{r['y']:.2f}", f"{r['width']:.2f}",
                f"{r['height']:.2f}", f"{r['area']:.1f}", len(r["doors"]), len(r["windows"]))
        s += [text(side_x + c, table_y + i * 18, v) for c, v in zip(cols, vals)]
    total = sum(r["area"] for r in rooms)
    s.append(text(side_x, table_y + (len(rooms) + 1) * 18 + 8, f"Floor area: {total:.1f} {unit}²", 12, weight=700))
    s.append("</svg>")
    return "\n".join(s)


def render_png(data, floor, path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle
    except ImportError:
        return False
    inp = data["input"]
    pw, pl, unit = inp["plot_width"], inp["plot_length"], inp["unit"]
    fig, ax = plt.subplots(figsize=(10 * min(1, pw / pl) + 1, 10 * min(1, pl / pw) + 1))
    ax.add_patch(Rectangle((0, 0), pw, pl, fill=False, linestyle="--"))
    for r in (r for r in data["rooms"] if r["floor"] == floor):
        ax.add_patch(Rectangle((r["x"], r["y"]), r["width"], r["height"],
                               facecolor=ROOMS.get(r["type"], ("", "#f1f5f9"))[1], edgecolor="#1e293b"))
        for items, color in ((r["doors"], "#b45309"), (r["windows"], "#0284c7")):
            for o in items:
                a, b, _ = opening_points(r, o)
                ax.plot([a[0], b[0]], [a[1], b[1]], color=color, lw=3)
        label = r["id"] if r["type"] == "corridor" else f"{r['label']}\n{r['width']:.1f}×{r['height']:.1f}"
        ax.text(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2, label, ha="center", va="center", fontsize=7)
    ax.set_xlim(-0.02 * pw, 1.02 * pw)
    ax.set_ylim(-0.02 * pl, 1.02 * pl)
    ax.set_aspect("equal")
    ax.set_xlabel(f"X ({unit}), East →")
    ax.set_ylabel(f"Y ({unit}), North →")
    ax.set_title(f"Floor {floor} of {inp['floors']}")
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return True


def generate_plots(json_path, out_dir, make_png=True, keep_rooms=False):
    """Draw every floor. Rooms that do not match the inputs are regenerated and
    written back to json_path (old file saved as .bak) so table and plan agree."""
    path = Path(json_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = validate_layout(data) if data.get("rooms") else ["no rooms in file"]
    if problems and not (keep_rooms and data.get("rooms")):
        print("Regenerating layout from inputs:")
        for p in problems[:10]:
            print(f"  - {p}")
        data = generate_layout(data.get("input") or data)
        shutil.copy(path, path.with_name(path.name + ".bak"))
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    else:
        data["input"] = read_inputs(data.get("input") or data)
        for r in data["rooms"]:
            r.setdefault("floor", 1)
            r.setdefault("label", r["type"].replace("_", " ").title())
            r.setdefault("area", round(r["width"] * r["height"], 2))
            r["doors"], r["windows"] = r.get("doors") or [], r.get("windows") or []

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in [*out.glob("floor_*.svg"), *out.glob("floor_*.png")]:
        old.unlink()
    created = []
    for f in sorted({r["floor"] for r in data["rooms"]}):
        svg = out / f"floor_{f}.svg"
        svg.write_text(build_floor_svg(data, f), encoding="utf-8")
        created.append(str(svg))
        if make_png and render_png(data, f, out / f"floor_{f}.png"):
            created.append(str(out / f"floor_{f}.png"))
    return created


def main():
    base = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Render Pyxelplot floor plans.")
    ap.add_argument("--input", default=str(base / "output.json"))
    ap.add_argument("--out", default=str(base.parent / "frontend" / "plots"))
    ap.add_argument("--no-png", action="store_true")
    ap.add_argument("--keep-rooms", action="store_true", help="draw the file's rooms even if they mismatch")
    args = ap.parse_args()
    try:
        files = generate_plots(args.input, args.out, not args.no_png, args.keep_rooms)
    except (OSError, ValueError, KeyError) as e:
        raise SystemExit(f"Error: {e}")
    print(f"Generated {len(files)} image(s):")
    for f in files:
        print(f"  - {f}")


if __name__ == "__main__":
    main()
