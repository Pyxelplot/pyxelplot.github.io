#!/usr/bin/env python3
"""Pyxelplot: generate and draw 2D floor plans that match the index.html form.

  generate_layout(form_inputs) -> output dict (input, summary, rooms, pillars, options)
  validate_layout(data)        -> list of mismatches between the inputs and the rooms/pillars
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
DEFAULT_BUFFER_M = 1.0 * FT_TO_M  # 0.3048 m (1 ft buffer on every side)

# Staircase defaults (roughly 4 ft clear flight width, residential comfort band)
STAIR_WIDTH_M = 4.0 * FT_TO_M     # 1.2192 m (4.0 ft)
STAIR_TARGET_RISER_M = 0.175      # ~167 mm at 3.0 m floor height (18 risers)
STAIR_TREAD_M = 0.27              # 2R + T ≈ 603 mm at 3.0 m floor height
STAIR_GAP_M = 0.10                # railing / well gap between flights in a U-shape
MAX_RISERS_PER_FLIGHT = 12        # split into two flights with a landing above 12 risers

# Plots no wider AND no longer than this get no corridor in the first three designs.
NO_CORRIDOR_MAX_WIDTH_M = 10.0
NO_CORRIDOR_MAX_LENGTH_M = 12.0

# Hard cap on total layouts (3 initially + 2 on a single "Show 2 more" click).
MAX_DESIGNS = 5

# Structural RCC pillar & pillar-free opening defaults (metres).
PILLAR_SIZE_M = 0.30
MAX_SPAN_M = 4.6
MIN_PILLAR_GAP_M = 1.1
OPENING_JAMB_M = 0.06
OPENING_GAP_M = 0.15
CORNER_NIB_M = 0.10

# form id: (default, min, max)   (lengths: defaults, mins, and maxes are in metres)
NUMBERS = {
    "plot_width": (12, 3, None), "plot_length": (15, 3, None),
    "slope_angle_deg": (0, 0, 45),
    "bedrooms": (3, 1, 12), "bathrooms": (2, 1, 10), "floors": (1, 1, 5),
    "living_rooms": (1, 1, 4), "kitchens": (1, 1, 3), "parking_spaces": (1, 0, 4),
    "setback_front": (DEFAULT_BUFFER_M, 0, None), "setback_rear": (DEFAULT_BUFFER_M, 0, None),
    "setback_left": (DEFAULT_BUFFER_M, 0, None), "setback_right": (DEFAULT_BUFFER_M, 0, None),
    "wall_height": (3.0, 2.4, None),
    "stair_width": (STAIR_WIDTH_M, 0.9, 2.5),
}
INTEGERS = {"bedrooms", "bathrooms", "floors", "living_rooms", "kitchens", "parking_spaces"}
LENGTHS = {"plot_width", "plot_length", "setback_front", "setback_rear",
           "setback_left", "setback_right", "wall_height", "stair_width"}
CHOICES = {
    "unit": ("m", "ft"),
    "facing": ("north", "south", "east", "west"),
    "terrain": ("flat", "sloped"),
    "weather": ("hot", "humid", "cold", "rainy"),
    "architectural_style": ("modern", "traditional", "minimalist", "tropical"),
    "stair_main_location": ("inside", "outside"),
    "stair_terrace_location": ("outside", "inside", "none"),
    "stair_shape": ("auto", "straight", "u_shape", "l_shape"),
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
    "bathroom": ("Bathroom", "#cffafe", 1.5, 5, 7),
    "dressing": ("Dressing", "#f3e8d8", 0, 0, 7),
    "master_bedroom": ("Master Bedroom", "#ede9fe", 2.8, 15, 8),
    "staircase": ("Staircase", "#f1f5f9", 3.4, 0, 9),
    "store": ("Store", "#eee7dc", 0, 0, 7),
    # a bedroom planned together with its attached bathroom; split after stacking
    "suite_bed": ("Bedroom", "#e0e7ff", 4.3, 15, 6),
    "suite_master": ("Master Bedroom", "#ede9fe", 4.3, 18, 8),
    "corridor": ("Corridor", "#f8fafc", 0, 0, 9),
}
EXTERIOR_STAIR_FILL = "#e0f2fe"
PUBLIC = {"living_room", "dining", "kitchen"}
MAIN_STAIR_ROLES = {"main", "main_arrival", "main_and_terrace"}
TERRACE_STAIR_ROLES = {"terrace", "main_and_terrace"}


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
        tol = 0.05 if key in LENGTHS else 0.0
        hi_lim = hi * scale + tol if hi is not None else None
        if not math.isfinite(val) or val < lo * scale - tol or (hi_lim is not None and val > hi_lim):
            limit = f"at least {lo * scale:.2f}" + (f" and at most {hi * scale:.2f}" if hi is not None else "")
            raise ValueError(f"{key} must be {limit}, got {val}")
        if key in INTEGERS:
            if val != int(val):
                raise ValueError(f"{key} must be a whole number, got {val}")
            val = int(val)
        out[key] = val
    limit = out["bedrooms"] + out["floors"]
    if out["bathrooms"] > limit:
        raise ValueError(f"Bathrooms cannot exceed bedrooms + floors ({limit}).")
    if out["terrain"] == "flat":
        out["slope_angle_deg"] = 0.0
    for key, default in CHECKS.items():
        val = raw.get(key, default)
        out[key] = val.strip().lower() in ("true", "1", "yes", "on") if isinstance(val, str) else bool(val)
    out["location"] = str(raw.get("location") or "").strip()
    out["user_notes"] = str(raw.get("user_notes") or "").strip()
    return out


# ---------------------------------------------------------------- staircases
def stair_geometry(rise_m, width_m, avail_len_m, avail_wid_m, prefer="auto", is_exterior=False):
    """Compute riser/tread counts, bend shape, flights, landings, and footprint (metres)."""
    w = max(0.9, float(width_m))
    risers = max(2, math.ceil(rise_m / STAIR_TARGET_RISER_M))
    riser_m = rise_m / risers
    tread_m = STAIR_TREAD_M

    r1 = math.ceil(risers / 2)
    r2 = risers - r1
    t1 = max(1, r1 - 1)
    t2 = max(1, r2 - 1)
    run1, run2 = t1 * tread_m, t2 * tread_m

    straight_split = risers > MAX_RISERS_PER_FLIGHT
    if straight_split:
        straight_d = run1 + w + run2 + w
    else:
        t_straight = max(1, risers - 1)
        straight_d = t_straight * tread_m + w
    straight_w = w

    u_w = 2.0 * w + STAIR_GAP_M
    u_d = max(run1, run2) + w

    l_w = run2 + w
    l_d = run1 + w

    dims = {
        "straight": (straight_w, straight_d, 0, 0),
        "u_shape": (u_w, u_d, 1, 180),
        "l_shape": (l_w, l_d, 1, 90),
    }
    fits_map = {
        name: (avail_wid_m >= fw - 1e-6 and avail_len_m >= fd - 1e-6)
        for name, (fw, fd, _, _) in dims.items()
    }

    if prefer in dims:
        shape = prefer
    elif is_exterior:
        order = ("straight", "u_shape", "l_shape")
        shape = next((s for s in order if fits_map[s]), "u_shape" if avail_wid_m >= u_w * 0.85 else "straight")
    else:
        order = ("u_shape", "l_shape", "straight")
        shape = next((s for s in order if fits_map[s]), "u_shape" if avail_wid_m >= u_w * 0.85 else "straight")

    fw, fd, bends, bend_angle = dims[shape]
    fits = fits_map[shape]
    notes = []
    if not fits:
        notes.append(
            f"{shape} staircase (~{w / FT_TO_M:.1f} ft wide) needs {fw:.2f} × {fd:.2f} m, "
            f"exceeding available {avail_wid_m:.2f} × {avail_len_m:.2f} m."
        )
    if max(r1, r2) > MAX_RISERS_PER_FLIGHT:
        notes.append(
            f"Floor height ({rise_m:.2f} m) needs {max(r1, r2)} risers in one flight; "
            f"consider an extra mid-landing (limit {MAX_RISERS_PER_FLIGHT} risers/flight)."
        )

    if shape == "straight":
        if straight_split:
            flights = [
                {"flight": 1, "risers": r1, "treads": t1,
                 "length_m": round(run1, 3), "width_m": round(w, 3), "angle_deg": 0},
                {"flight": 2, "risers": r2, "treads": t2,
                 "length_m": round(run2, 3), "width_m": round(w, 3), "angle_deg": 0},
            ]
            landings = [
                {"name": "mid_landing", "width_m": round(w, 3), "depth_m": round(w, 3)},
                {"name": "arrival_landing", "width_m": round(w, 3), "depth_m": round(w, 3)},
            ]
        else:
            t_straight = max(1, risers - 1)
            flights = [
                {"flight": 1, "risers": risers, "treads": t_straight,
                 "length_m": round(t_straight * tread_m, 3), "width_m": round(w, 3), "angle_deg": 0},
            ]
            landings = [{"name": "arrival_landing", "width_m": round(w, 3), "depth_m": round(w, 3)}]
    elif shape == "u_shape":
        flights = [
            {"flight": 1, "risers": r1, "treads": t1,
             "length_m": round(run1, 3), "width_m": round(w, 3), "angle_deg": 0},
            {"flight": 2, "risers": r2, "treads": t2,
             "length_m": round(run2, 3), "width_m": round(w, 3), "angle_deg": 180},
        ]
        landings = [{"name": "mid_landing", "width_m": round(u_w, 3), "depth_m": round(w, 3)}]
    else:
        flights = [
            {"flight": 1, "risers": r1, "treads": t1,
             "length_m": round(run1, 3), "width_m": round(w, 3), "angle_deg": 0},
            {"flight": 2, "risers": r2, "treads": t2,
             "length_m": round(run2, 3), "width_m": round(w, 3), "angle_deg": 90},
        ]
        landings = [{"name": "corner_landing", "width_m": round(w, 3), "depth_m": round(w, 3)}]

    return {
        "shape": shape,
        "bends": bends,
        "bend_angle_deg": bend_angle,
        "width_m": round(w, 3),
        "rise_m": round(rise_m, 3),
        "risers": risers,
        "riser_m": round(riser_m, 3),
        "tread_m": tread_m,
        "footprint_w_m": round(fw, 3),
        "footprint_d_m": round(fd, 3),
        "flights": flights,
        "landings": landings,
        "fits": fits,
        "warning": " ".join(notes) if notes else None,
    }


def choose_outside_stair(inp, U, V, rise_m, stair_w):
    """Fit the exterior stair strictly inside the buffered buildable area [0, U] x [0, V]
    so the perimeter buffer (default 1 ft on every side) is preserved and only the exact
    stair notch is carved out of the adjacent rooms."""
    prefer = inp["stair_shape"]
    max_sw = max(0.9, U * 0.45)

    def candidate(mode):
        spec = stair_geometry(rise_m, stair_w, V, max_sw, prefer=mode, is_exterior=True)
        if mode == "l_shape":
            sw = min(stair_w, max_sw, V * 0.35)
            run1 = spec["flights"][0]["length_m"]
            run2 = spec["flights"][1]["length_m"]
            fits = (sw >= stair_w - 1e-6 and V >= run1 + sw - 1e-6 and U >= run2 + sw - 1e-6)
            spec = dict(spec)
            spec["fits"] = fits
            if not fits and not spec.get("warning"):
                spec["warning"] = (
                    f"l_shape staircase needs {run1 + stair_w:.2f} m along side and "
                    f"{run2 + stair_w:.2f} m along rear inside the plot buffer."
                )
            return {
                "mode": "l_shape",
                "spec": spec,
                "sw": sw,
                "sd": min(V, run1 + sw),
                "run1": min(run1, max(0.0, V - sw)),
                "run2": min(run2, max(0.0, U - sw)),
                "area": sw * min(V, run1 + sw) + sw * min(run2, max(0.0, U - sw)),
            }

        req_w = spec["footprint_w_m"]
        sw = min(req_w, max_sw)
        sd = min(V, spec["footprint_d_m"])
        fits = (req_w <= max_sw + 1e-6 and spec["footprint_d_m"] <= V + 1e-6)
        spec = dict(spec)
        spec["fits"] = fits
        if not fits and not spec.get("warning"):
            spec["warning"] = (
                f"{mode} staircase (~{stair_w / FT_TO_M:.1f} ft wide) needs "
                f"{req_w:.2f} × {spec['footprint_d_m']:.2f} m, exceeding {sw:.2f} × {V:.2f} m."
            )
        return {
            "mode": mode,
            "spec": spec,
            "sw": sw,
            "sd": sd,
            "area": sw * sd,
        }

    if prefer in ("straight", "u_shape", "l_shape"):
        return candidate(prefer)

    # Auto: prefer narrow straight notch first (leaves rear wall untouched), then U, then L.
    cands = [candidate(m) for m in ("straight", "u_shape", "l_shape")]
    for c in cands:
        if c["spec"]["fits"]:
            return c
    return min(cands, key=lambda c: c["area"])


def make_stair_dict(floor_num, u0, u1, v0, v1, col, location, role, spec,
                    in_setback=False, exterior_side=None, stair_leg=None):
    """Build a room dict for a staircase keeping type='staircase' for compatibility."""
    d = {
        "type": "staircase",
        "floor": floor_num,
        "u0": u0, "u1": u1, "v0": v0, "v1": v1,
        "col": col,
        "is_exterior": (location == "outside"),
        "stair_location": location,
        "stair_role": role,
        "stair_shape": spec["shape"],
        "stair_bends": spec["bends"],
        "bend_angle_deg": spec["bend_angle_deg"],
        "stair_width_m": spec["width_m"],
        "footprint_w_m": spec["footprint_w_m"],
        "footprint_d_m": spec["footprint_d_m"],
        "risers": spec["risers"],
        "riser_m": spec["riser_m"],
        "tread_m": spec["tread_m"],
        "flights": spec["flights"],
        "landings": spec["landings"],
        "in_setback": in_setback,
        "exterior_side": exterior_side,
        "stair_fits": spec["fits"],
    }
    if stair_leg is not None:
        d["stair_leg"] = stair_leg
    if spec.get("warning"):
        d["stair_warning"] = spec["warning"]
    return d


def stair_label(r):
    tag = "Out" if r.get("is_exterior") else "In"
    role = r.get("stair_role", "main")
    base = {
        "main": f"Stair ({tag})",
        "main_arrival": f"Stair Arr ({tag})",
        "terrace": f"Terrace Stair ({tag})",
        "main_and_terrace": f"Stair→Terr ({tag})",
    }.get(role, f"Stair ({tag})")
    if r.get("stair_leg") is not None:
        base += f" L{r['stair_leg']}"
    return base


# ---------------------------------------------------------------- layout
def program(inp, all_attached=False):
    """Room types per floor. Unless all_attached, floors get one common bathroom each,
    ground floor first, and the remaining bathrooms are attached to bedrooms, master first."""
    n = inp["floors"]
    floors = [[] for _ in range(n)]
    floors[0] += ["garage"] * inp["parking_spaces"]
    floors[0] += ["living_room"] * inp["living_rooms"] + ["kitchen"] * inp["kitchens"]
    if inp["dining_room"]:
        floors[0].append("dining")
    upper = list(range(1, n)) or [0]
    commons = 0 if all_attached else min(n, inp["bathrooms"])
    attached = inp["bathrooms"] - commons
    taken = [0] * n

    def emptiest(choices):
        return min(choices, key=lambda i: (sum(ROOMS[t][2] for t in floors[i]), i))

    for i in range(inp["bedrooms"]):
        choices = upper
        if all_attached:
            choices = [f for f in range(n) if not taken[f]] or upper
        f = emptiest(choices)
        taken[f] += 1
        if i < attached:
            floors[f].append("suite_master" if i == 0 else "suite_bed")
        else:
            floors[f].append("master_bedroom" if i == 0 else "bedroom")
    if inp["study_room"]:
        floors[emptiest(upper)].append("study")
    if inp["has_balcony"]:
        floors[-1].append("balcony")
    for f in range(commons):
        floors[f].append("bathroom")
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
    fixed = sum(ROOMS[t][2] for t in types if t == "bathroom")
    if mins > depth and fixed < depth and fixed < mins:
        sizes = [ROOMS[t][2] if t == "bathroom" else (depth - fixed) * ROOMS[t][2] / (mins - fixed)
                 for t in types]
    elif mins > depth:
        sizes = [depth * ROOMS[t][2] / mins for t in types]
    else:
        sizes = [ROOMS[t][2] + (depth - mins) * ROOMS[t][3] / weights for t in types]
    v, out = 0.0, []
    for t, s in zip(types, sizes):
        out.append((t, v, v + s))
        v += s
    return out, mins > depth + 1e-9


def stack_around_notch(types, v_start, v_end, u0, u1, notch_u0, v_cut, notch_at="front"):
    """Stack column rooms across [v_start, v_end] with a clean step at v_cut so rooms
    beside the stair tuck into [notch_u0, u1] and rooms clear of the stair expand to [u0, u1],
    eliminating dead strips inside the 1 ft plot buffer."""
    if not types or v_end <= v_start + 1e-6:
        return [], False

    depth = v_end - v_start
    if notch_at == "front":
        if v_cut <= v_start + 1e-6:
            placed, sq = stack(types, depth)
            return [(t, u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        if v_cut >= v_end - 1e-6 or len(types) == 1:
            placed, sq = stack(types, depth)
            return [(t, notch_u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        u_front, u_back = notch_u0, u0
    else:  # rear notch (L-shape leg 1)
        if v_cut >= v_end - 1e-6:
            placed, sq = stack(types, depth)
            return [(t, u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        if v_cut <= v_start + 1e-6 or len(types) == 1:
            placed, sq = stack(types, depth)
            return [(t, notch_u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        u_front, u_back = u0, notch_u0

    d_front = v_cut - v_start
    d_back = v_end - v_cut
    best_k, best_key = 1, None
    for k in range(1, len(types)):
        min_f = sum(ROOMS[t][2] for t in types[:k])
        min_b = sum(ROOMS[t][2] for t in types[k:])
        sq_pen = max(0.0, min_f - d_front) + max(0.0, min_b - d_back)
        imbalance = abs((d_front / max(min_f, 0.1)) - (d_back / max(min_b, 0.1)))
        key = (sq_pen > 1e-6, round(sq_pen, 4), round(imbalance, 4))
        if best_key is None or key < best_key:
            best_key = key
            best_k = k

    p_front, sq_f = stack(types[:best_k], d_front)
    p_back, sq_b = stack(types[best_k:], d_back)
    out = [(t, u_front, u1, a + v_start, b + v_start) for t, a, b in p_front]
    out += [(t, u_back, u1, a + v_cut, b + v_cut) for t, a, b in p_back]
    return out, (sq_f or sq_b)


# Bathroom size rules (metres)
BATH_MIN_WIDTH_M = 1.5            # shorter side
BATH_MIN_LENGTH_M = 2.1           # longer side
BED_TO_BATH_RANGE = (3.0, 4.0)    # bedroom area / bathroom area
BATH_IDEAL_SHAPE = 1.5            # preferred length : width
DRESSING_MIN_M = 1.0


def split_suites(rooms):
    """Carve each attached bathroom (and a dressing area if wide enough) off its bedroom."""
    indoor = [r for r in rooms if not r.get("is_exterior")]
    left, right = min(r["u0"] for r in indoor), max(r["u1"] for r in indoor)
    extra = []

    def record_suite_door(room, p, q, target_type):
        room.setdefault("suite_door_walls", []).append((p, q, 0.75, target_type))

    for bed in [r for r in rooms if r["type"].startswith("suite_")]:
        bed["type"] = "master_bedroom" if bed["type"] == "suite_master" else "bedroom"
        u0, u1, v0, v1 = bed["u0"], bed["u1"], bed["v0"], bed["v1"]
        orig_left = bed.get("ext_left", abs(u0 - left) < 1e-6)
        orig_right = bed.get("ext_right", abs(u1 - right) < 1e-6)
        orig_back = bed.get("ext_back", False)
        width, depth = u1 - u0, v1 - v0
        strip = min(2.2, max(BATH_MIN_WIDTH_M, depth * 0.3)) if depth >= 3.9 else depth * 0.38
        cut = v1 - strip
        sleeping = width * (cut - v0)
        target = min(sleeping / 3.0, max(sleeping / 4.0, BATH_IDEAL_SHAPE * strip * strip))
        shortest = BATH_MIN_LENGTH_M if strip < BATH_MIN_LENGTH_M else BATH_MIN_WIDTH_M
        length = min(width, 3.2, max(shortest, target / strip))
        if width - length < 0.9 and width <= 3.6:
            length = width
        elif width - length < 0.9:
            length = width - 0.9
        bed["v1"] = cut
        bed["ext_back"] = False
        bath = dict(bed, type="bathroom", v0=cut, v1=v1, ensuite=True, attached_to=bed["type"],
                    ext_front=False, ext_back=orig_back, ext_left=orig_left, ext_right=orig_right)
        bath.pop("extra", None)
        bath.pop("suite_door_walls", None)
        outside_left = orig_left and not orig_right
        if width - length > 1e-6:
            rest = dict(bath, type="dressing", via="bedroom", to="bedroom")
            rest.pop("suite_door_walls", None)
            if outside_left:
                bath["u1"] = rest["u0"] = u0 + length
                bath["ext_right"] = False
                rest["ext_left"] = False
                wall_u = bath["u1"]
            else:
                bath["u0"] = rest["u1"] = u1 - length
                bath["ext_left"] = False
                rest["ext_right"] = False
                wall_u = bath["u0"]
            record_suite_door(rest, (rest["u0"], cut), (rest["u1"], cut), bed["type"])
            record_suite_door(bath, (wall_u, cut), (wall_u, v1), "dressing")
            bath["via"] = bath["to"] = "dressing"
            extra.append(rest)
        else:
            record_suite_door(bath, (u0, cut), (u1, cut), bed["type"])
            bath["via"] = bath["to"] = "bedroom"
        extra.append(bath)
    return rooms + extra


def fit_bathrooms(rooms):
    """Trim oversized bathrooms; the space left over becomes a dressing area on the corridor side."""
    def area(r):
        return (r["u1"] - r["u0"]) * (r["v1"] - r["v0"])

    indoor = [r for r in rooms if not r.get("is_exterior")]
    left, right = min(r["u0"] for r in indoor), max(r["u1"] for r in indoor)
    beds = [r for r in rooms if "bedroom" in r["type"]]
    extra = []
    for bath in [r for r in rooms if r["type"] == "bathroom" and not r.get("ensuite")]:
        if bath["v1"] - bath["v0"] >= 3.3:
            end = bath["v0"] + 2.4
            store = dict(bath, type="store", v0=end, ext_front=False, ext_back=bath.get("ext_back", False))
            extra.append(store)
            bath["v1"] = end
            bath["ext_back"] = False
        ref = [b for b in beds if b["floor"] == bath["floor"]] or beds
        if not ref:
            continue
        bed = sum(map(area, ref)) / len(ref)
        width, depth = bath["u1"] - bath["u0"], bath["v1"] - bath["v0"]
        smallest, largest = bed / BED_TO_BATH_RANGE[1], bed / BED_TO_BATH_RANGE[0]
        if area(bath) <= largest + 1e-6:
            continue
        target = min(largest, max(smallest, BATH_IDEAL_SHAPE * depth * depth))
        short_needed = BATH_MIN_LENGTH_M if depth < BATH_MIN_LENGTH_M else BATH_MIN_WIDTH_M
        new_width = max(target / depth, short_needed)
        if width - new_width < DRESSING_MIN_M:
            new_width = width - DRESSING_MIN_M
            if new_width < short_needed:
                continue
        is_left = bath.get("ext_left", abs(bath["u0"] - left) < 1e-6)
        is_right = bath.get("ext_right", abs(bath["u1"] - right) < 1e-6)
        rest = dict(bath, type="dressing")
        if is_left and not is_right:
            bath["u1"] = rest["u0"] = bath["u0"] + new_width
            bath["ext_right"] = False
            rest["ext_left"] = False
            rest["corridor_side"] = "right"
        elif is_right:
            bath["u0"] = rest["u1"] = bath["u1"] - new_width
            bath["ext_left"] = False
            rest["ext_right"] = False
            rest["corridor_side"] = "left"
        else:
            continue
        bath["via"] = "dressing"
        extra.append(rest)
    return rooms + extra


def layout_local(inp, U, V, mirror, flip_public, flip_private, plan="central", ratio=0.5, zoned=False,
                 all_attached=False, bath_last=False):
    """Rooms in local coords inside the buffered box [0, U] x [0, V].
    Exterior stairs carve only their exact notch (allowing a non-rectangular house outline)."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    rise_m = inp["wall_height"] * k
    stair_w = inp["stair_width"] * k

    floors = program(inp, all_attached)
    n_floors = len(floors)

    main_loc = inp["stair_main_location"] if n_floors > 1 else "none"
    terrace_loc = inp["stair_terrace_location"]

    needs_in_main = (main_loc == "inside")
    needs_out_main = (main_loc == "outside")
    needs_in_terrace = (terrace_loc == "inside")
    needs_out_terrace = (terrace_loc == "outside")

    ext_plan = None
    if needs_out_main or needs_out_terrace:
        ext_plan = choose_outside_stair(inp, U, V, rise_m, stair_w)

    def role_for(fi, is_inside):
        is_top = (fi == n_floors - 1)
        has_m = needs_in_main if is_inside else needs_out_main
        has_t = needs_in_terrace if is_inside else needs_out_terrace
        if not is_top:
            return "main" if has_m else None
        if has_m and has_t:
            return "main_and_terrace"
        if has_m:
            return "main_arrival"
        if has_t:
            return "terrace"
        return None

    rooms, tight = [], False
    for fi, types in enumerate(floors):
        in_role = role_for(fi, is_inside=True)
        ext_role = role_for(fi, is_inside=False)
        has_ext = bool(ext_plan and ext_role)
        ext_mode = ext_plan["mode"] if has_ext else None
        sw = ext_plan["sw"] if has_ext else 0.0

        # Base column layout across the full buffered width [0, U]
        floor_corr = min(1.2, max(0.9, U * 0.12), U * 0.3)
        if plan.startswith("open"):
            floor_corr = 0.0
            left = U * ratio if U >= 4.2 else U
            spans = [(0.0, left), (left, U)] if U >= 4.2 else [(0.0, U)]
            hall = (left, left)
        elif plan != "side":
            left = (U - floor_corr) * ratio
            spans, hall = [(0.0, left), (left + floor_corr, U)], (left, left + floor_corr)
        else:
            # Put side corridor on the right pre-mirror so col 0 always sits cleanly at u = 0
            spans, hall = [(0.0, U - floor_corr)], (U - floor_corr, U)

        # Ensure rooms beside the exterior stair stay comfortable (>= 2.2 m wide)
        if has_ext and len(spans) == 2 and spans[0][1] - sw < 2.2:
            need = 2.2 - (spans[0][1] - sw)
            avail = (U - (hall[1])) - 2.2
            shift = min(need, max(0.0, avail))
            if shift > 1e-6:
                left = spans[0][1] + shift
                spans = [(0.0, left), (left + floor_corr, U)]
                hall = (left, left + floor_corr)

        n_cols = len(spans)
        f_v1 = V - sw if (has_ext and ext_mode == "l_shape") else V
        col0_w = spans[0][1] - spans[0][0]
        in_spec = None
        if in_role:
            in_spec = stair_geometry(rise_m, stair_w, f_v1 * 0.45, col0_w,
                                     prefer=inp["stair_shape"], is_exterior=False)
        stair_d = min(in_spec["footprint_d_m"], f_v1 * 0.45) if in_role else 0.0

        start = 0.0
        floor_items = []
        ext_fd = ext_plan["sd"] if (has_ext and ext_mode != "l_shape") else 0.0

        if plan.endswith("hall") and fi == 0:
            types = list(types)
            bays = types.count("garage")
            start = 4.5 if bays else min(4.5, max(3.0, f_v1 * 0.25))
            types.remove("living_room")
            types = [t for t in types if t != "garage"]
            # Align short front stair (e.g. U-shape) flush with hall depth to avoid a small corner gap
            if has_ext and ext_mode != "l_shape" and ext_fd < start and start - ext_fd <= 1.5:
                ext_fd = start
            front_u0 = sw if (has_ext and ext_mode != "l_shape") else 0.0
            front_U = U - front_u0
            bay_w = 3.0 if (not bays or 3.0 * bays <= front_U - 1.5) else front_U / (bays + 1)
            for i in range(bays):
                floor_items.append({"type": "garage", "floor": 1,
                                    "u0": front_u0 + bay_w * i, "u1": front_u0 + bay_w * (i + 1),
                                    "v0": 0.0, "v1": start, "col": None,
                                    "ext_left": (i == 0), "ext_right": False,
                                    "ext_front": True, "ext_back": False})
            floor_items.append({"type": "living_room", "floor": 1,
                                "u0": front_u0 + bay_w * bays, "u1": U,
                                "v0": 0.0, "v1": start, "col": None, "hall": hall,
                                "ext_left": (bays == 0), "ext_right": True,
                                "ext_front": True, "ext_back": False})

        cols = split_columns(types, stair_d, n_cols)
        day = [t for t in types if ROOMS[t][4] <= 4]
        night = [t for t in types if ROOMS[t][4] > 4]
        if zoned and n_cols == 2 and day and night:
            cols = [night, day]

        # Collapse unused column & corridor on sparse upper levels
        merged_open = False
        if n_cols == 2 and (not cols[0] or not cols[1]):
            merged_types = cols[0] + cols[1]
            rem_depth = f_v1 - start - stair_d
            if not in_role or rem_depth >= sum(ROOMS[t][2] for t in merged_types) - 1e-6:
                cols = [merged_types]
                spans = [(0.0, U)]
                floor_corr = 0.0
                if in_role:
                    in_spec = stair_geometry(rise_m, stair_w, f_v1 * 0.45, U,
                                             prefer=inp["stair_shape"], is_exterior=False)
                merged_open = not plan.startswith("open")

        # L-shape leg 2 reach along rear edge [V - sw, V]
        leg1_v0 = max(start, V - sw - ext_plan["run1"]) if (has_ext and ext_mode == "l_shape") else V
        leg2_u1 = (sw + ext_plan["run2"]) if (has_ext and ext_mode == "l_shape") else 0.0

        for ci, col in enumerate(cols):
            def order(t):
                k_ord = ROOMS[t][4]
                if (flip_public and t in PUBLIC) or (flip_private and k_ord >= 5):
                    k_ord = {True: 4, False: 16}[t in PUBLIC] - k_ord
                return k_ord
            col.sort(key=lambda t: 20 if bath_last and t == "bathroom" else order(t))
            u0, u1 = spans[ci]
            # Only stop a column at V - sw if L-shape leg 2 actually reaches over it
            col_top = (V - sw) if (has_ext and ext_mode == "l_shape" and u0 < leg2_u1 - 1e-6) else V
            v_end = col_top - (stair_d if ci == 0 else 0.0)

            if ci == 0 and has_ext and u1 - sw >= 1.8:
                if ext_mode == "l_shape":
                    placed_u, squeezed = stack_around_notch(
                        col, start, v_end, u0, u1, sw, leg1_v0, notch_at="back"
                    )
                else:
                    placed_u, squeezed = stack_around_notch(
                        col, start, v_end, u0, u1, sw, ext_fd, notch_at="front"
                    )
            else:
                # Fallback if column is too narrow to place rooms beside stair
                eff_u0 = sw if (ci == 0 and has_ext) else u0
                placed, squeezed = stack(col, v_end - start)
                placed_u = [(t, eff_u0, u1, a + start, b + start) for t, a, b in placed]

            tight |= squeezed
            for t, ru0, ru1, v0, v1 in placed_u:
                d = {
                    "type": t, "floor": fi + 1, "u0": ru0, "u1": ru1,
                    "v0": v0, "v1": v1, "col": ci,
                    "ext_left": (ci == 0),
                    "ext_right": (abs(ru1 - U) < 1e-6),
                    "ext_front": (abs(v0) < 1e-6),
                    "ext_back": (abs(v1 - col_top) < 1e-6),
                }
                if merged_open or plan.startswith("open"):
                    d["open"] = True
                floor_items.append(d)

            if ci == 0 and in_role:
                in_u0 = sw if (has_ext and ext_mode != "l_shape" and ext_fd > v_end + 1e-6) else u0
                if has_ext and ext_mode == "l_shape" and leg1_v0 < col_top - 1e-6:
                    in_u0 = sw
                st = make_stair_dict(
                    fi + 1, in_u0, u1, v_end, col_top, ci,
                    location="inside", role=in_role, spec=in_spec,
                )
                st["ext_left"] = True
                st["ext_right"] = (abs(u1 - U) < 1e-6)
                st["ext_front"] = (abs(v_end) < 1e-6)
                st["ext_back"] = True
                if merged_open or plan.startswith("open"):
                    st["open"] = True
                floor_items.append(st)

        if floor_corr:
            corr_top = (V - sw) if (has_ext and ext_mode == "l_shape" and hall[0] < leg2_u1 - 1e-6) else V
            floor_items.append({
                "type": "corridor", "floor": fi + 1,
                "u0": hall[0], "u1": hall[1], "v0": start, "v1": corr_top, "col": None,
                "ext_left": (abs(hall[0]) < 1e-6),
                "ext_right": (abs(hall[1] - U) < 1e-6),
                "ext_front": (abs(start) < 1e-6),
                "ext_back": (abs(corr_top - V) < 1e-6),
            })

        # Add exterior staircase strictly inside [0, U] x [0, V]
        if has_ext:
            spec = ext_plan["spec"]
            if ext_mode == "l_shape":
                st1 = make_stair_dict(
                    fi + 1, 0.0, sw, leg1_v0, V, None,
                    location="outside", role=ext_role, spec=spec,
                    in_setback=False, exterior_side="left", stair_leg=1,
                )
                if merged_open or plan.startswith("open"):
                    st1["open"] = True
                floor_items.append(st1)
                if leg2_u1 > sw + 1e-6:
                    st2 = make_stair_dict(
                        fi + 1, sw, leg2_u1, V - sw, V, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=False, exterior_side="left", stair_leg=2,
                    )
                    if merged_open or plan.startswith("open"):
                        st2["open"] = True
                    floor_items.append(st2)
            else:
                st_out = make_stair_dict(
                    fi + 1, 0.0, sw, 0.0, ext_fd, None,
                    location="outside", role=ext_role, spec=spec,
                    in_setback=False, exterior_side="left",
                )
                if merged_open or plan.startswith("open"):
                    st_out["open"] = True
                floor_items.append(st_out)
            tight |= not spec["fits"]

        rooms.extend(floor_items)

    if plan.startswith("open"):
        for r in rooms:
            r["open"] = True

    if mirror:
        for r in rooms:
            r["u0"], r["u1"] = U - r["u1"], U - r["u0"]
            r["ext_left"], r["ext_right"] = r.get("ext_right", False), r.get("ext_left", False)
            if "hall" in r:
                r["hall"] = (U - r["hall"][1], U - r["hall"][0])
            if r.get("exterior_side") == "left":
                r["exterior_side"] = "right"

    rooms = fit_bathrooms(split_suites(rooms))

    if plan.startswith("open") or any(r.get("open") for r in rooms):
        connect_rooms(rooms, U, V)
    return rooms, tight


# ---------------------------------------------------------------- structural pillars & clearance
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
    """Prefer full desired width with standard jamb (0.06 m), then tighter jamb (0.02 / 0.01 m).
    Only fall back narrower than desired_width after checking tighter jambs, picking widest span."""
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
    """Return list of any door/window vs pillar or door vs window overlaps."""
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
    """Compute structural RCC columns in local (u, v) metres.
    Every pillar starts on Floor 1 (ground/foundation) so upper-floor rooms and
    walls over a large ground hall or open space are continuously supported."""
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
        if r["type"] in ("dressing", "store") or r.get("ensuite") or r.get("via") == "dressing":
            continue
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
    """Without a corridor, join rooms through shared walls, preferring to walk through
    living spaces rather than bedrooms or bathrooms, avoiding structural pillars."""
    cost = {"dressing": 1, "living_room": 1, "dining": 1, "staircase": 1, "kitchen": 3, "study": 6,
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
        if not any(r.get("open") for r in here):
            continue
        for r in here:
            r["open"] = True
            r.pop("extra", None)
            r.pop("_door_modes", None)
            if not r.get("ensuite"):
                r.pop("to", None)
                r.pop("through", None)

        indoor = [r for r in here if r["type"] != "garage" and not r.get("is_exterior") and not r.get("ensuite")]
        if floor == 1:
            usable = list(indoor)
        else:
            usable = [
                r for r in here
                if r["type"] != "garage" and not r.get("ensuite")
                and r.get("stair_leg") != 2
                and not (r.get("is_exterior") and r.get("stair_role") == "terrace")
            ]
        if not usable:
            continue

        if floor == 1:
            rank = ["living_room", "dining", "kitchen"]
            root = min(usable, key=lambda r: (rank.index(r["type"]) if r["type"] in rank else 9, r["v0"]))
            if root.get("ext_front", root["v0"] < 1e-6):
                door(root, (root["u0"], root["v0"]), (root["u1"], root["v0"]), 1.1, "exterior", is_main_entry=True)
            else:
                edge = root["u0"] if root.get("ext_left") else root["u1"]
                door(root, (edge, root["v0"]), (edge, root["v1"]), 1.1, "exterior", is_main_entry=True)
            root["to"] = "exterior"
        else:
            root = min(
                usable,
                key=lambda r: (0 if (r["type"] == "staircase" and r.get("stair_role") in MAIN_STAIR_ROLES)
                               else (1 if r["type"] == "staircase" else 9), r["v0"]),
            )
            root["to"] = "staircase"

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
            if room.get("is_exterior") and room is not root:
                continue
            for nxt in usable:
                wall_ = None if id(nxt) in done else shared(nxt, room)
                new = total + cost.get(room["type"], 100)
                if wall_ and new < best.get(id(nxt), 1e9):
                    best[id(nxt)] = new
                    n += 1
                    queue.append((new, n, nxt, room, wall_))

        for ext in [r for r in here if r.get("is_exterior") and r.get("stair_role") == "terrace"
                    and r.get("stair_leg") != 2 and id(r) != id(root)]:
            cands = [(cost.get(r["type"], 50), shared(ext, r), r) for r in indoor if shared(ext, r)]
            if cands:
                cands.sort(key=lambda x: x[0])
                door(ext, *cands[0][1], 0.9, cands[0][2]["type"], peer=cands[0][2])
                ext["to"] = cands[0][2]["type"]


def _resolve_suite_doors(local, pillars_local):
    """Place suite doors recorded by split_suites() cleanly clear of structural pillars."""
    for r in local:
        r.pop("suite_extra", None)
        walls = r.get("suite_door_walls")
        if not walls:
            continue
        fp = [pl for pl in pillars_local if r["floor"] <= pl["top_floor"]]
        for p, q, width, target_type in walls:
            along_u = abs(p[1] - q[1]) < 1e-6
            fixed = p[1] if along_u else p[0]
            lo, hi = sorted((p[0], q[0]) if along_u else (p[1], q[1]))
            extra_blk = []
            for _, ep, eq, _, _ in r.get("extra", []) + r.get("suite_extra", []):
                e_along = abs(ep[1] - eq[1]) < 1e-6
                efixed = ep[1] if e_along else ep[0]
                if e_along == along_u and abs(efixed - fixed) < 1e-4:
                    elo, ehi = sorted((ep[0], eq[0]) if e_along else (ep[1], eq[1]))
                    extra_blk.append((elo - OPENING_GAP_M, ehi + OPENING_GAP_M))
            seg = _choose_opening_segment(fp, along_u, fixed, lo, hi, min(width, max(0.55, hi - lo - 0.1)),
                                          prefer="center", min_width=0.55, extra_blocked=extra_blk)
            if not seg:
                continue
            s0, s1, actual_mode = seg
            pt0, pt1 = ((s0, fixed), (s1, fixed)) if along_u else ((fixed, s0), (fixed, s1))
            r.setdefault("suite_extra", []).append(("door", pt0, pt1, 2.1, 0.0))
            r.setdefault("_door_modes", {})[_mode_key(pt0, pt1)] = actual_mode


def envelope(inp):
    """Buildable rectangle (x0, y0, x1, y1) in metres."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    f, r, le, ri = (inp[f"setback_{s}"] * k for s in ("front", "rear", "left", "right"))
    sides = {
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


def stair_plan_details(r, inp, box, k):
    """Return world-space tread lines, landings, divider, and climb arrow for 2D drawing."""
    u0, u1, v0, v1 = r["u0"], r["u1"], r["v0"], r["v1"]
    rw, rd = u1 - u0, v1 - v0
    w = r.get("stair_width_m", STAIR_WIDTH_M)
    shape = r.get("stair_shape", "straight")
    flights = r.get("flights") or []
    leg = r.get("stair_leg")
    side = r.get("exterior_side")

    def wpt(u, v):
        x, y = to_world(inp["facing"], box, u, v)
        return [round(x / k, 3), round(y / k, 3)]

    def poly(a0, b0, a1, b1):
        return [wpt(a0, b0), wpt(a1, b0), wpt(a1, b1), wpt(a0, b1)]

    def treads_v(a0, a1, b0, b1, count):
        n = max(1, int(count))
        step = (b1 - b0) / n
        return [[wpt(a0, b0 + i * step), wpt(a1, b0 + i * step)] for i in range(n + 1)]

    def treads_u(a0, a1, b0, b1, count):
        n = max(1, int(count))
        step = (a1 - a0) / n
        return [[wpt(a0 + i * step, b0), wpt(a0 + i * step, b1)] for i in range(n + 1)]

    treads, landings, divider, arrow = [], [], None, []

    if leg == 1:
        corner_d = min(w, rd * 0.45)
        corner_v = v1 - corner_d
        landings.append(poly(u0, corner_v, u1, v1))
        t1 = flights[0]["treads"] if flights else 8
        treads.extend(treads_v(u0, u1, v0, corner_v, t1))
        umid = (u0 + u1) / 2
        turn_u = (u1 - 0.08) if side == "left" else (u0 + 0.08)
        arrow = [wpt(umid, v0 + min(0.2, (corner_v - v0) * 0.15)),
                 wpt(umid, corner_v + corner_d / 2),
                 wpt(turn_u, corner_v + corner_d / 2)]
        return {"treads": treads, "landings": landings, "divider": divider, "arrow": arrow}

    if leg == 2:
        t2 = flights[1]["treads"] if len(flights) > 1 else 8
        treads.extend(treads_u(u0, u1, v0, v1, t2))
        vmid = (v0 + v1) / 2
        if side == "left":
            arrow = [wpt(u0 + 0.08, vmid), wpt(u1 - min(0.2, rw * 0.15), vmid)]
        else:
            arrow = [wpt(u1 - 0.08, vmid), wpt(u0 + min(0.2, rw * 0.15), vmid)]
        return {"treads": treads, "landings": landings, "divider": divider, "arrow": arrow}

    fw = r.get("footprint_w_m", rw)
    if not r.get("is_exterior") and rw > fw + 0.05:
        if r.get("ext_left") and not r.get("ext_right"):
            su0, su1 = u1 - fw, u1
        elif r.get("ext_right") and not r.get("ext_left"):
            su0, su1 = u0, u0 + fw
        else:
            su0, su1 = u0, u0 + fw
    else:
        su0, su1 = u0, u1
    srw = su1 - su0
    sv0, sv1 = v0, v1
    srd = sv1 - sv0

    if shape == "u_shape":
        gap = min(STAIR_GAP_M, max(0.04, srw * 0.06))
        lane = (srw - gap) / 2
        land_d = min(lane, srd * 0.38)
        t1 = flights[0]["treads"] if flights else 8
        t2 = flights[1]["treads"] if len(flights) > 1 else 8
        landings.append(poly(su0, sv1 - land_d, su1, sv1))
        treads.extend(treads_v(su0, su0 + lane, sv0, sv1 - land_d, t1))
        treads.extend(treads_v(su1 - lane, su1, sv0, sv1 - land_d, t2))
        divider = [wpt(su0 + lane + gap / 2, sv0), wpt(su0 + lane + gap / 2, sv1 - land_d)]
        pad = min(0.2, (sv1 - land_d - sv0) * 0.15)
        arrow = [
            wpt(su0 + lane / 2, sv0 + pad),
            wpt(su0 + lane / 2, sv1 - land_d / 2),
            wpt(su1 - lane / 2, sv1 - land_d / 2),
            wpt(su1 - lane / 2, sv0 + pad),
        ]
    elif shape == "l_shape":
        lw = min(w, srw * 0.48, srd * 0.48)
        t1 = flights[0]["treads"] if flights else 8
        t2 = flights[1]["treads"] if len(flights) > 1 else 8
        if r.get("is_exterior"):
            turn_right = (side != "right")
        else:
            turn_right = (r.get("ext_left") and not r.get("ext_right"))
        if turn_right:
            landings.append(poly(su0, sv1 - lw, su0 + lw, sv1))
            treads.extend(treads_v(su0, su0 + lw, sv0, sv1 - lw, t1))
            treads.extend(treads_u(su0 + lw, su1, sv1 - lw, sv1, t2))
            arrow = [
                wpt(su0 + lw / 2, sv0 + min(0.2, (srd - lw) * 0.15)),
                wpt(su0 + lw / 2, sv1 - lw / 2),
                wpt(su1 - min(0.2, (srw - lw) * 0.15), sv1 - lw / 2),
            ]
        else:
            landings.append(poly(su1 - lw, sv1 - lw, su1, sv1))
            treads.extend(treads_v(su1 - lw, su1, sv0, sv1 - lw, t1))
            treads.extend(treads_u(su0, su1 - lw, sv1 - lw, sv1, t2))
            arrow = [
                wpt(su1 - lw / 2, sv0 + min(0.2, (srd - lw) * 0.15)),
                wpt(su1 - lw / 2, sv1 - lw / 2),
                wpt(su0 + min(0.2, (srw - lw) * 0.15), sv1 - lw / 2),
            ]
    else:
        umid = (su0 + su1) / 2
        if len(flights) == 2:
            t1 = max(1, flights[0]["treads"])
            t2 = max(1, flights[1]["treads"])
            arr_d = min(w, srd * 0.18)
            mid_d = min(w, srd * 0.22)
            rem = max(0.2, srd - arr_d - mid_d)
            va = sv0
            vb = va + rem * t1 / (t1 + t2)
            vc = vb + mid_d
            vd = sv1 - arr_d
            treads.extend(treads_v(su0, su1, va, vb, t1))
            landings.append(poly(su0, vb, su1, vc))
            treads.extend(treads_v(su0, su1, vc, vd, t2))
            landings.append(poly(su0, vd, su1, sv1))
            arrow = [wpt(umid, va + min(0.2, rem * 0.08)), wpt(umid, sv1 - arr_d * 0.5)]
        else:
            t1 = flights[0]["treads"] if flights else 10
            arr_d = min(w, srd * 0.22)
            treads.extend(treads_v(su0, su1, sv0, sv1 - arr_d, t1))
            landings.append(poly(su0, sv1 - arr_d, su1, sv1))
            arrow = [wpt(umid, sv0 + min(0.2, (srd - arr_d) * 0.15)), wpt(umid, sv1 - arr_d * 0.5)]

    return {"treads": treads, "landings": landings, "divider": divider, "arrow": arrow}


def openings(r, inp, U, V, k, floor_pillars=(), extra_openings=()):
    """Doors and windows as (kind, (u, v) start, (u, v) end, height, sill) in metres,
    placed clear of structural pillars and existing openings."""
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
                is_ext = side in ("front", "back") and (r.get("ext_front", v0 < 1e-6) or r.get("ext_back", v1 > V - 1e-6))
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

    if t == "staircase" and r.get("is_exterior"):
        if r.get("stair_leg") == 2:
            return out
        entry_w = min(0.95, r.get("stair_width_m", STAIR_WIDTH_M))
        add("door", "front", entry_w, door_h, prefer="center")
        if r.get("floor", 1) > 1 and not r.get("open"):
            house_side = "right" if r.get("exterior_side") == "left" else "left"
            add("door", house_side, min(0.9, entry_w), door_h, prefer="auto")
        return out

    if t == "corridor":
        if r["floor"] == 1 and r.get("ext_front", v0 < 1e-6):
            add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        return out
    if t == "garage":
        if r.get("ext_front", v0 < 1e-6):
            add("door", "front", 2.6, door_h, prefer="center")
        return out
    if "hall" in r:
        add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        add("door", "back", 0.9, door_h, prefer="center", range_override=(r["hall"][0], r["hall"][1]))
        for side, edge in (("left", r.get("ext_left", False)), ("right", r.get("ext_right", False))):
            if edge:
                add("window", side, 1.8, min(1.2, wall_h - 0.9), 0.9, prefer="center")
        return out

    inner = r.get("corridor_side") or ("right" if (r.get("ext_left") and not r.get("ext_right")) else "left")
    if not r.get("open") and not r.get("ensuite"):
        add("door", inner, 0.75 if t == "bathroom" else 0.9, door_h, prefer="auto")
    if t == "balcony":
        return out

    width = {"bathroom": 0.6, "staircase": 1.0}.get(t, 1.5)
    width *= {"modern": 1.15, "traditional": 1.0, "minimalist": 0.95, "tropical": 1.25}[inp["architectural_style"]]
    outer = []
    if r.get("ext_left", u0 < 1e-6):
        outer.append("left")
    if r.get("ext_right", u1 > U - 1e-6):
        outer.append("right")
    if r.get("ext_front", v0 < 1e-6):
        outer.append("front")
    if r.get("ext_back", v1 > V - 1e-6):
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


def facing_conflicts(local):
    """Common bathrooms directly across the corridor from, or opening into, a kitchen or dining room."""
    food = [r for r in local if r["type"] in ("kitchen", "dining")]
    count = 0
    for bath in [r for r in local if r["type"] == "bathroom" and not r.get("ensuite")]:
        if bath.get("open"):
            entry = [bath] + [r for r in local if r["type"] == "dressing" and not r.get("ensuite")
                              and r["floor"] == bath["floor"] and abs(r["v0"] - bath["v0"]) < 1e-6]
            count += any(r.get("to") in ("kitchen", "dining") for r in entry)
        else:
            count += any(f["floor"] == bath["floor"] and None not in (f["col"], bath["col"])
                         and f["col"] != bath["col"]
                         and min(f["v1"], bath["v1"]) - max(f["v0"], bath["v0"]) > 0.3 for f in food)
    return count


def build_design(inp, box, U, V, local, tight):
    """Turn one local layout into output rooms, pillars, warnings and summary."""
    unit = inp["unit"]
    k = FT_TO_M if unit == "ft" else 1.0
    ns = inp["facing"] in ("north", "south")

    def q(metres):
        return round(metres / k, 3)

    pillars_local = compute_pillars_local(local, U, V, inp["floors"])
    if any(r.get("open") for r in local):
        connect_rooms(local, U, V, pillars_local)
    _resolve_suite_doors(local, pillars_local)

    rooms, counts, small, stair_warnings = [], {}, [], []
    unfit_stairs = 0
    local.sort(key=lambda r: (r["floor"], r["v0"], r["u0"]))
    for n, r in enumerate(local, 1):
        t = r["type"]
        counts[t] = counts.get(t, 0) + 1
        a = to_world(inp["facing"], box, r["u0"], r["v0"])
        b = to_world(inp["facing"], box, r["u1"], r["v1"])
        x0, x1 = sorted((q(a[0]), q(b[0])))
        y0, y1 = sorted((q(a[1]), q(b[1])))
        if t == "staircase":
            label = stair_label(r)
        else:
            label = ROOMS[t][0]
            if t not in ("corridor", "master_bedroom", "dining", "study", "balcony"):
                label += f" {counts[t]}"
        if t == "bathroom":
            label = f"{'Attached' if r.get('ensuite') else 'Common'} Bath {counts[t]}"
        room = {"id": f"R{n:02d}", "type": t, "label": label, "floor": r["floor"],
                "x": x0, "y": y0, "width": round(x1 - x0, 3), "height": round(y1 - y0, 3),
                "doors": [], "windows": []}
        room["area"] = round(room["width"] * room["height"], 2)

        if t == "staircase":
            for key in ("is_exterior", "stair_location", "stair_role", "stair_shape",
                        "stair_bends", "bend_angle_deg", "risers", "tread_m", "riser_m",
                        "flights", "landings", "in_setback", "exterior_side", "stair_fits"):
                if key in r:
                    room[key] = r[key]
            room["stair_width"] = q(r.get("stair_width_m", STAIR_WIDTH_M))
            if "stair_leg" in r:
                room["stair_leg"] = r["stair_leg"]
            if r.get("stair_warning") and r["stair_warning"] not in stair_warnings:
                stair_warnings.append(r["stair_warning"])
            if not r.get("stair_fits", True):
                unfit_stairs += 1
            room["stair_draw"] = stair_plan_details(r, inp, box, k)

        fp = [pl for pl in pillars_local if r["floor"] <= pl["top_floor"]]
        extra_ops = r.get("extra", []) + r.get("suite_extra", [])
        base_ops = openings(r, inp, U, V, k, floor_pillars=fp, extra_openings=extra_ops)
        all_ops = [(op, False) for op in base_ops] + [(op, True) for op in extra_ops]
        for (kind, p, s, height, sill), is_extra in all_ops:
            _placement = r.get("_door_modes", {}).get(_mode_key(p, s)) if kind == "door" else None
            outside = (
                (abs(p[0] - s[0]) < 1e-6 and (
                    (r.get("ext_left") and abs(p[0] - r["u0"]) < 1e-6)
                    or (r.get("ext_right") and abs(p[0] - r["u1"]) < 1e-6)))
                or (abs(p[1] - s[1]) < 1e-6 and (
                    (r.get("ext_front") and abs(p[1] - r["v0"]) < 1e-6)
                    or (r.get("ext_back") and abs(p[1] - r["v1"]) < 1e-6)))
            )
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
                if r.get("is_exterior"):
                    item["connects_to"] = r.get("to", "exterior") if is_extra else "exterior"
                elif t in ("corridor", "garage") or ("hall" in r and wall == {
                    "south": "south", "north": "north", "east": "east", "west": "west"}[inp["facing"]]):
                    item["connects_to"] = "exterior"
                else:
                    item["connects_to"] = r.get("via", "corridor")
                if _placement:
                    item["placement"] = _placement
            else:
                item["sill_height"] = q(sill)
                item["shading_overhang"] = q({"rainy": 0.9, "humid": 0.75, "cold": 0.35, "hot": 0.8}[inp["weather"]])
            if kind == "door" and r.get("open") and t != "garage" and not r.get("is_exterior"):
                item["connects_to"] = "exterior" if outside else r.get("to", "exterior")
            items.append(item)

        short, long_ = sorted((r["u1"] - r["u0"], r["v1"] - r["v0"]))
        if t == "staircase":
            if not r.get("stair_fits", True):
                need = (max(0.9, r.get("stair_width_m", STAIR_WIDTH_M) - 0.05), 1.8)
                if short < need[0] - 0.01 or long_ < need[1] - 0.01:
                    small.append(label)
        else:
            need = {"garage": (2.4, 4.5), "bathroom": (BATH_MIN_WIDTH_M, BATH_MIN_LENGTH_M),
                    "dressing": (0.9, 1.0), "balcony": (1.0, 2.0), "corridor": (0.9, 3.0)}.get(t, (2.1, 2.4))
            if short < need[0] - 0.01 or long_ < need[1] - 0.01:
                small.append(label)
        rooms.append(room)

    pillars = []
    for idx, p in enumerate(pillars_local, 1):
        wx, wy = to_world(inp["facing"], box, p["u"], p["v"])
        pillars.append({
            "id": f"P{idx:02d}", "x": q(wx), "y": q(wy), "size": q(PILLAR_SIZE_M),
            "kind": p["kind"], "floors": p["floors"], "top_floor": p["top_floor"],
            "grounded": True, "inside_ground_room": p["inside_ground_room"], "reason": p["reason"],
        })

    warnings = []
    transfer_pillars = [p for p in pillars if p["kind"] == "transfer"]
    garage_pillars = [p for p in transfer_pillars if p["inside_ground_room"] == "garage"]
    gnd_room_pillars = [p for p in transfer_pillars if p["inside_ground_room"] and p["inside_ground_room"] != "garage"]
    if transfer_pillars:
        if gnd_room_pillars:
            hit_names = sorted({ROOMS[p["inside_ground_room"]][0] for p in gnd_room_pillars})
            warnings.append(f"Structural pillars: {len(gnd_room_pillars)} transfer pillar(s) start from Floor 1 inside "
                            f"{', '.join(hit_names)} to support upper-floor walls.")
        if garage_pillars:
            warnings.append(f"Structural warning: {len(garage_pillars)} transfer pillar(s) fall inside Parking; "
                            "consider a transfer beam or wider bay.")
        elif not gnd_room_pillars:
            warnings.append(f"Structural pillars: {len(transfer_pillars)} transfer pillar(s) anchored from Floor 1 "
                            "support upper-floor spans/overhangs.")
    if tight:
        warnings.append("The requested rooms do not fit at comfortable sizes, so some were shrunk. "
                        "Add a floor, enlarge the plot or remove rooms.")
    if small:
        warnings.append("Below practical minimum size: " + ", ".join(small) + ".")
    warnings.extend(stair_warnings)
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
                                         "floors", "wall_height", "stair_main_location",
                                         "stair_terrace_location", "stair_width", "stair_shape")}
    sloped = inp["terrain"] == "sloped"
    bw, bl = (box[2] - box[0]) / k, (box[3] - box[1]) / k
    plot_area = round(inp["plot_width"] * inp["plot_length"], 2)
    floor1_area = sum(r["area"] for r in rooms if r["floor"] == 1)
    unused_area = round(max(0.0, plot_area - floor1_area), 2)
    unused_pct = round(100 * unused_area / plot_area, 1)
    if unused_pct > 20.0:
        warnings.append(
            f"Setbacks leave {unused_area:.1f} {unit}² ({unused_pct:.1f}%) of the plot unused. "
            "Reduce the front/rear/side setbacks to gain more house area."
        )

    notes = climate_notes(inp)
    if sloped:
        notes.append("Step the foundation along the slope and add perimeter drainage.")
    roof = {"rainy": "Pitched Gable Roof (30 deg slope)", "humid": "Ventilated Sloped Roof",
            "cold": "Insulated Steep Roof", "hot": "Flat Cool Roof with Parapet & Insulation"}
    ext_stair_area = round(sum(r["area"] for r in rooms if r.get("is_exterior")), 2)
    total_area = round(sum(r["area"] for r in rooms), 2)
    summary.update(
        location=inp["location"] or "Unspecified",
        plot_area=plot_area,
        buildable_width=round(bw, 2), buildable_length=round(bl, 2),
        buildable_area=round(bw * bl, 2),
        indoor_built_area=round(total_area - ext_stair_area, 2),
        exterior_stair_area=ext_stair_area,
        total_built_area=total_area,
        unused_setback_area=unused_area,
        unused_pct=unused_pct,
        floor_height=inp["wall_height"], vastu_preference=inp["vastu_preference"],
        foundation_type="Stepped Plinth & Retaining Wall" if sloped else "Reinforced Concrete Slab-on-Grade",
        roof_type=roof[inp["weather"]], climate_recommendations=notes, warnings=warnings)
    floor_area = summary["total_built_area"]
    bare = [str(f) for f in range(inp["bathrooms"] + 1, inp["floors"] + 1)]
    if bare:
        warnings.append(f"No bathroom on floor {', '.join(bare)}: add more bathrooms to cover every floor.")
    facing = facing_conflicts(local)
    if facing:
        warnings.append("A common bathroom faces the kitchen or dining room; this plot leaves no better spot.")
    through = sum(r.get("through", False) for r in local)
    if through:
        warnings.append("No corridor: some rooms are reached through a bedroom or bathroom.")
    unreachable = [r for r in local if r.get("open") and r["type"] != "garage"
                   and not r.get("is_exterior") and "to" not in r]
    if unreachable:
        warnings.append("No corridor: not every room could be given a door.")
    hall = sum(r["area"] for r in rooms if r["type"] == "corridor")
    living = [r for r in rooms if r["type"] in ("living_room", "dining", "kitchen", "study", "bedroom", "master_bedroom")]
    glass = sum(w["width"] * w["height"] for r in living for w in r["windows"])
    shapes = [max(r["width"], r["height"]) / max(min(r["width"], r["height"]), 0.01) for r in living]
    summary.update(
        ground_coverage_pct=round(100 * floor1_area / plot_area, 1),
        floor_area_ratio=round(floor_area / plot_area, 2),
        circulation_pct=round(100 * hall / floor_area, 1),
        daylight_pct=round(100 * glass / max(sum(r["area"] for r in living), 0.01), 1),
        pillar_count=len(pillars),
        transfer_pillar_count=len(transfer_pillars),
        pillar_size=q(PILLAR_SIZE_M))

    dark = sum(not r["windows"] for r in living)
    pairs = [(a, b) for a in rooms for b in rooms
             if a["type"] == "kitchen" and b["type"] == "dining" and a["floor"] == b["floor"]]
    near = not pairs or any(math.dist((a["x"] + a["width"] / 2, a["y"] + a["height"] / 2),
                                      (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)) * k <= 4 for a, b in pairs)
    score = (100 - 10 * facing - 8 * through - 40 * bool(unreachable) - 25 * tight - 12 * unfit_stairs
             - 4 * len(small) - 6 * dark
             - 8 * sum(max(0, s - 1.6) for s in shapes) / max(len(shapes), 1)
             - 0.4 * max(0, summary["circulation_pct"] - 10) - (0 if near else 6)
             - 8 * sum(w.startswith("Vastu") for w in warnings)
             - 5 * len(garage_pillars) - 1 * len(gnd_room_pillars))
    return {"score": max(0, round(score)), "summary": summary, "rooms": rooms, "pillars": pillars, "facing": facing}


def difference(a, b):
    """0 to 1: how differently two designs arrange rooms (mirror images count as equal)."""
    (plan_a, x), (plan_b, y) = a["sig"], b["sig"]
    if plan_a != plan_b:
        return 1.0
    swapped = {(f, t, None if c is None else 1 - c, v) for f, t, c, v in y}
    return 1 - max(len(x & y), len(x & swapped)) / max(len(x), len(y), 1)


def ranked_designs(inp, all_attached=False):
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
                    for last in flags:
                        local, tight = layout_local(inp, U, V, mirror, a, b, plan, ratio, zoned, all_attached, last)
                        if plan.endswith("hall") and any(r["v1"] <= r["v0"] for r in local):
                            continue
                        design = build_design(inp, box, U, V, local, tight)
                        design["name"] = name
                        sig = {(r["floor"], r["type"], r["col"], round(r["v0"] / (1.0 if r["col"] is not None else 9)))
                               for r in local if r["type"] not in ("corridor", "staircase")}
                        design["sig"] = (plan, sig)
                        design["open"] = plan.startswith("open")
                        pool.append(design)

    chosen = []
    if small_plot:
        opened = [d for d in pool if d["open"]]
        for threshold in (0.35, 0.2, 0.01, 0.0):
            while len(chosen) < 3:
                fresh = [d for d in opened if all(d["rooms"] != c["rooms"] and difference(d, c) >= threshold
                                                  for c in chosen)]
                if not fresh:
                    break
                chosen.append(max(fresh, key=lambda d: (-d["facing"], d["score"])))
        if len(chosen) < 3:
            pool = []
    clean = [d for d in pool if not d["facing"]]
    for source, limit in ((clean, MAX_DESIGNS), (pool, MAX_DESIGNS)):
        for threshold in (0.35, 0.2, 0.01):
            while len(chosen) < limit:
                fresh = [d for d in source if all(difference(d, c) >= threshold for c in chosen)]
                if not fresh:
                    break
                used = [c["sig"][0] for c in chosen]
                chosen.append(max(fresh, key=lambda d: d["score"] - 10 * used.count(d["sig"][0])))
    for d in chosen:
        del d["sig"], d["open"], d["facing"]
    return chosen


def generate_layout(raw_inputs, offset=0, count=3):
    """Return `count` designs starting at `offset` (capped at MAX_DESIGNS total);
    the first is also mirrored at top level."""
    inp = read_inputs(raw_inputs)
    designs = ranked_designs(inp)
    if inp["floors"] <= inp["bathrooms"] == inp["bedrooms"]:
        common, private = designs, ranked_designs(inp, all_attached=True)
        for d in common:
            d["name"] += " (with common bath)"
        for d in private:
            d["name"] += " (all baths attached)"
        designs = []
        for source in (common, private, common, private, common):
            if source:
                designs.append(source.pop(0))
        while common or private:
            designs += [source.pop(0) for source in (common, private) if source]
    designs = designs[:MAX_DESIGNS]
    offset = max(0, int(offset))
    count = max(0, min(MAX_DESIGNS - offset, int(count)))
    options = designs[offset:offset + count]
    result = {"input": inp, "options": options, "has_more": offset + len(options) < len(designs)}
    if options:
        result.update(summary=options[0]["summary"], rooms=options[0]["rooms"], pillars=options[0]["pillars"])
    return result


# ---------------------------------------------------------------- validation
def validate_layout(data):
    """Compare the rooms and pillars with the inputs. An empty list means they match."""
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

    if inp["floors"] > 1:
        want_main = inp["stair_main_location"]
        for f in range(1, inp["floors"]):
            has_main = any(
                r.get("type") == "staircase" and r.get("floor", 1) == f
                and r.get("stair_location") == want_main
                and r.get("stair_role") in MAIN_STAIR_ROLES
                for r in rooms
            )
            if not has_main:
                problems.append(f"floor {f}: missing {want_main} floor-to-floor staircase")
        has_arrival = any(
            r.get("type") == "staircase" and r.get("floor", 1) == inp["floors"]
            and r.get("stair_location") == want_main
            and r.get("stair_role") in MAIN_STAIR_ROLES
            for r in rooms
        )
        if not has_arrival:
            problems.append(f"floor {inp['floors']}: missing {want_main} staircase arrival")

    want_terrace = inp["stair_terrace_location"]
    if want_terrace != "none":
        has_terrace = any(
            r.get("type") == "staircase" and r.get("floor", 1) == inp["floors"]
            and r.get("stair_location") == want_terrace
            and r.get("stair_role") in TERRACE_STAIR_ROLES
            for r in rooms
        )
        if not has_terrace:
            problems.append(f"floor {inp['floors']}: missing {want_terrace} terrace staircase")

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
    for p in data.get("pillars") or []:
        if (p["x"] < -eps or p["y"] < -eps or p["x"] > inp["plot_width"] + eps
                or p["y"] > inp["plot_length"] + eps):
            problems.append(f"{p.get('id', 'pillar')} is outside the plot")
        if 1 not in (p.get("floors") or [1]):
            problems.append(f"{p.get('id', 'pillar')} is not anchored to Floor 1")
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
    tr_count = sum(1 for p in floor_pillars if p.get("kind") == "transfer")
    scale = 640 / max(pw, pl)
    left, top = 60, 100
    side_x = left + pw * scale + 40
    k = FT_TO_M if unit == "ft" else 1.0

    def pt(x, y):
        return left + x * scale, top + (pl - y) * scale

    def text(x, y, s, size=11, anchor="start", weight=400, halo=False):
        extra = ' paint-order="stroke" stroke="#ffffff" stroke-width="3" stroke-linejoin="round"' if halo else ""
        return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:.1f}" text-anchor="{anchor}" '
                f'font-weight="{weight}" fill="#0f172a"{extra}>{html.escape(str(s))}</text>')

    def line(a, b, color, width, dash=""):
        return (f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" '
                f'stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def rect(x, y, w, h, fill, stroke="#1e293b", width=2, dash=""):
        px, py = pt(x, y + h)
        return (f'<rect x="{px:.1f}" y="{py:.1f}" width="{w * scale:.1f}" height="{h * scale:.1f}" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def poly_svg(coords, fill, stroke="#475569", width=1):
        pts = " ".join(f"{pt(x, y)[0]:.1f},{pt(x, y)[1]:.1f}" for x, y in coords)
        return f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>'

    main_lbl = inp["stair_main_location"] if inp["floors"] > 1 else "n/a"
    sum_ = data.get("summary") or {}
    cov_pct = sum_.get("ground_coverage_pct")
    unused_txt = f" | Buffer: {sum_['unused_setback_area']:.1f} {unit}² ({sum_['unused_pct']:.1f}%)" if "unused_setback_area" in sum_ else ""
    info = [
        f"Plot: {pw:g} × {pl:g} {unit}, facing {inp['facing']}",
        f"Location: {inp['location'] or 'not given'}",
        f"Terrain: {inp['terrain']} ({inp['slope_angle_deg']:g}°), climate: {inp['weather']}",
        f"Style: {inp['architectural_style']}, wall height {inp['wall_height']:g} {unit}",
        f"Buffer F/R/L/R: {inp['setback_front']:g} / {inp['setback_rear']:g} / "
        f"{inp['setback_left']:g} / {inp['setback_right']:g} {unit}",
        f"Stairs: main={main_lbl}, terrace={inp['stair_terrace_location']}, "
        f"width={inp['stair_width']:.2f} {unit}, shape={inp['stair_shape']}",
    ]
    if cov_pct is not None:
        info.append(f"Coverage: {cov_pct:.1f}%{unused_txt}")
    if floor_pillars:
        info.append(f"Pillars on Floor {floor}: {len(floor_pillars)} ({tr_count} transfer, grounded from Floor 1)")
    legend_y = top + 18 + len(info) * 17
    pillar_legend_h = 20 if floor_pillars else 0
    table_y = legend_y + 28 + pillar_legend_h
    width = int(side_x + 495)
    height = int(max(top + pl * scale + 70, table_y + len(rooms) * 18 + 60))
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
         f'viewBox="0 0 {width} {height}" font-family="Arial, sans-serif">',
         f'<rect width="{width}" height="{height}" fill="#f8fafc"/>',
         text(left, 34, f"Pyxelplot: Floor {floor} of {inp['floors']}", 20, weight=700),
         text(left, 56, f"All dimensions in {unit}. Dashed outer line is plot boundary. North is up.", 12),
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
        if r["type"] == "staircase" and r.get("is_exterior"):
            s.append(rect(r["x"], r["y"], r["width"], r["height"],
                          EXTERIOR_STAIR_FILL, "#334155", 1.8, "6,3"))
        else:
            fill = ROOMS.get(r["type"], ("", "#f1f5f9"))[1]
            s.append(rect(r["x"], r["y"], r["width"], r["height"], fill))

        draw = r.get("stair_draw")
        if r["type"] == "staircase" and draw:
            land_fill = "#bae6fd" if r.get("is_exterior") else "#cbd5e1"
            for lp in draw.get("landings") or []:
                s.append(poly_svg(lp, land_fill, "#475569", 1.0))
            for a, b in draw.get("treads") or []:
                s.append(line(pt(*a), pt(*b), "#64748b", 0.9))
            if draw.get("divider"):
                a, b = draw["divider"]
                s.append(line(pt(*a), pt(*b), "#334155", 1.4))
            arrow = draw.get("arrow") or []
            if len(arrow) >= 2:
                apts = [pt(px, py) for px, py in arrow]
                d_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in apts)
                s.append(f'<polyline points="{d_str}" fill="none" stroke="#0f172a" stroke-width="1.5"/>')
                p1, p2 = apts[-2], apts[-1]
                dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                mag = math.hypot(dx, dy)
                if mag > 1e-3:
                    ux, uy = dx / mag, dy / mag
                    ah = max(5.0, min(9.0, 0.22 * scale))
                    aw = ah * 0.55
                    lpt = (p2[0] - ux * ah - uy * aw, p2[1] - uy * ah + ux * aw)
                    rpt = (p2[0] - ux * ah + uy * aw, p2[1] - uy * ah - ux * aw)
                    s.append(f'<polygon points="{p2[0]:.1f},{p2[1]:.1f} {lpt[0]:.1f},{lpt[1]:.1f} '
                             f'{rpt[0]:.1f},{rpt[1]:.1f}" fill="#0f172a"/>')

    for r in rooms:
        for d in r["doors"]:
            a, b, n = opening_points(r, d)
            h, e = pt(*a), pt(*b)
            s.append(line(h, e, "#ffffff", 4))
            if d["width"] * k > 1.5:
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

    for r in rooms:
        cx, cy = pt(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
        w_px, h_px = r["width"] * scale, r["height"] * scale
        is_stair = r["type"] == "staircase"
        if r["type"] != "corridor" and w_px >= 56 and h_px >= 34:
            size = max(7.5, min(11.5, w_px / 11))
            s.append(text(cx, cy - 3, r["label"], size, "middle", 700, halo=is_stair))
            sub = f"{r['width']:.1f} × {r['height']:.1f} {unit}"
            if is_stair and r.get("stair_shape"):
                short_shape = {"u_shape": "U-180°", "l_shape": "L-90°", "straight": "Straight"}.get(r["stair_shape"], "")
                sub = f"{short_shape} | {r.get('risers', '')}R"
            s.append(text(cx, cy + 10, sub, size - 1, "middle", halo=is_stair))
        else:
            s.append(text(cx, cy + 3, r["id"], 9, "middle", halo=is_stair))

    for p in floor_pillars:
        px, py = pt(p["x"], p["y"])
        sz = max(6.0, float(p.get("size", PILLAR_SIZE_M / k)) * scale)
        is_tr = p.get("kind") == "transfer"
        p_fill = "#dc2626" if is_tr else "#0f172a"
        s.append(f'<rect x="{px - sz / 2:.1f}" y="{py - sz / 2:.1f}" width="{sz:.1f}" height="{sz:.1f}" '
                 f'fill="{p_fill}" stroke="#ffffff" stroke-width="1.2"/>')
        if is_tr:
            d = sz / 2 - 1.2
            s.append(line((px - d, py - d), (px + d, py + d), "#ffffff", 1.1))
            s.append(line((px + d, py - d), (px - d, py + d), "#ffffff", 1.1))
            s.append(text(px + sz / 2 + 2, py - sz / 2 + 2, p.get("id", "P"), 8, "start", 700, halo=True))

    for i, row in enumerate(info):
        s.append(text(side_x, top + 12 + i * 17, row, 12))

    s.append(f'<rect x="{side_x:.1f}" y="{legend_y - 9:.1f}" width="16" height="11" '
             f'fill="{ROOMS["staircase"][1]}" stroke="#1e293b" stroke-width="1.4"/>')
    s.append(text(side_x + 22, legend_y, "Inside staircase", 11))
    s.append(f'<rect x="{side_x + 128:.1f}" y="{legend_y - 9:.1f}" width="16" height="11" '
             f'fill="{EXTERIOR_STAIR_FILL}" stroke="#334155" stroke-width="1.4" stroke-dasharray="4,2"/>')
    s.append(text(side_x + 150, legend_y, "Outside staircase", 11))

    if floor_pillars:
        ply = legend_y + 19
        s.append(f'<rect x="{side_x:.1f}" y="{ply - 9:.1f}" width="10" height="10" fill="#0f172a" stroke="#ffffff" stroke-width="1"/>')
        s.append(text(side_x + 15, ply, "Column (corner/grid)", 10.5))
        s.append(f'<rect x="{side_x + 135:.1f}" y="{ply - 9:.1f}" width="10" height="10" fill="#dc2626" stroke="#7f1d1d" stroke-width="1"/>')
        s.append(f'<line x1="{side_x + 135:.1f}" y1="{ply - 9:.1f}" x2="{side_x + 145:.1f}" y2="{ply + 1:.1f}" stroke="#fef2f2" stroke-width="1"/>')
        s.append(f'<line x1="{side_x + 135:.1f}" y1="{ply + 1:.1f}" x2="{side_x + 145:.1f}" y2="{ply - 9:.1f}" stroke="#fef2f2" stroke-width="1"/>')
        s.append(text(side_x + 150, ply, "Transfer pillar (from Floor 1)", 10.5))

    cols = (0, 36, 170, 218, 266, 316, 368, 418, 455)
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
        from matplotlib.patches import Polygon, Rectangle
    except ImportError:
        return False
    inp = data["input"]
    pw, pl, unit = inp["plot_width"], inp["plot_length"], inp["unit"]
    fig, ax = plt.subplots(figsize=(10 * min(1, pw / pl) + 1, 10 * min(1, pl / pw) + 1))
    ax.add_patch(Rectangle((0, 0), pw, pl, fill=False, linestyle="--"))
    for r in (r for r in data["rooms"] if r["floor"] == floor):
        is_ext_stair = (r["type"] == "staircase" and r.get("is_exterior"))
        face = EXTERIOR_STAIR_FILL if is_ext_stair else ROOMS.get(r["type"], ("", "#f1f5f9"))[1]
        ls = "--" if is_ext_stair else "-"
        ax.add_patch(Rectangle((r["x"], r["y"]), r["width"], r["height"],
                               facecolor=face, edgecolor="#1e293b", linestyle=ls))
        draw = r.get("stair_draw")
        if r["type"] == "staircase" and draw:
            lface = "#bae6fd" if is_ext_stair else "#cbd5e1"
            for lp in draw.get("landings") or []:
                ax.add_patch(Polygon(lp, closed=True, facecolor=lface, edgecolor="#475569", lw=0.7))
            for a, b in draw.get("treads") or []:
                ax.plot([a[0], b[0]], [a[1], b[1]], color="#64748b", lw=0.6)
            if draw.get("divider"):
                a, b = draw["divider"]
                ax.plot([a[0], b[0]], [a[1], b[1]], color="#334155", lw=1.0)
            arrow = draw.get("arrow") or []
            if len(arrow) >= 2:
                xs = [p[0] for p in arrow]
                ys = [p[1] for p in arrow]
                if len(arrow) > 2:
                    ax.plot(xs[:-1], ys[:-1], color="#0f172a", lw=1.0)
                ax.annotate("", xy=(xs[-1], ys[-1]), xytext=(xs[-2], ys[-2]),
                            arrowprops=dict(arrowstyle="->", color="#0f172a", lw=1.0))
        for items, color in ((r["doors"], "#b45309"), (r["windows"], "#0284c7")):
            for o in items:
                a, b, _ = opening_points(r, o)
                ax.plot([a[0], b[0]], [a[1], b[1]], color=color, lw=3)
        label = r["id"] if r["type"] == "corridor" else f"{r['label']}\n{r['width']:.1f}×{r['height']:.1f}"
        ax.text(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2, label,
                ha="center", va="center", fontsize=6.5,
                bbox=dict(boxstyle="round,pad=0.12", facecolor="white", alpha=0.65, edgecolor="none")
                if r["type"] == "staircase" else None)
    for p in (p for p in (data.get("pillars") or []) if floor in (p.get("floors") or [1])):
        sz = float(p.get("size", 0.3))
        is_tr = p.get("kind") == "transfer"
        color = "#dc2626" if is_tr else "#0f172a"
        ax.add_patch(Rectangle((p["x"] - sz / 2, p["y"] - sz / 2), sz, sz,
                               facecolor=color, edgecolor="#ffffff", linewidth=0.8, zorder=6))
        if is_tr:
            d = sz * 0.38
            ax.plot([p["x"] - d, p["x"] + d], [p["y"] - d, p["y"] + d], color="#ffffff", lw=0.8, zorder=7)
            ax.plot([p["x"] + d, p["x"] - d], [p["y"] - d, p["y"] + d], color="#ffffff", lw=0.8, zorder=7)
    ax.set_xlim(-0.03 * pw, 1.03 * pw)
    ax.set_ylim(-0.03 * pl, 1.03 * pl)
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
    data.setdefault("pillars", [])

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
