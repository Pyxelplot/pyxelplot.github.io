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

# Staircase defaults (roughly 4 ft clear flight width, residential comfort band)
STAIR_WIDTH_M = 4.0 * FT_TO_M   # 1.2192 m (4.0 ft)
STAIR_TARGET_RISER_M = 0.175    # ~167 mm at 3.0 m floor height (18 risers)
STAIR_TREAD_M = 0.27            # 2R + T ≈ 603 mm at 3.0 m floor height
STAIR_GAP_M = 0.10              # railing / well gap between flights in a U-shape
MAX_RISERS_PER_FLIGHT = 12      # split into two flights with a landing above 12 risers

# Plots no wider AND no longer than this get no corridor in the first three designs.
NO_CORRIDOR_MAX_WIDTH_M = 10.0
NO_CORRIDOR_MAX_LENGTH_M = 12.0

# form id: (default, min, max)   (lengths: defaults, mins, and maxes are in metres)
NUMBERS = {
    "plot_width": (12, 3, None), "plot_length": (15, 3, None),
    "slope_angle_deg": (0, 0, 45),
    "bedrooms": (3, 1, 12), "bathrooms": (2, 1, 10), "floors": (1, 1, 5),
    "living_rooms": (1, 1, 4), "kitchens": (1, 1, 3), "parking_spaces": (1, 0, 4),
    "setback_front": (1.5, 0, None), "setback_rear": (1.0, 0, None),
    "setback_left": (1.0, 0, None), "setback_right": (1.0, 0, None),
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
    "bathroom": ("Bathroom", "#cffafe", 1.5, 3, 7),
    "master_bedroom": ("Master Bedroom", "#ede9fe", 2.8, 15, 8),
    "staircase": ("Staircase", "#f1f5f9", 3.4, 0, 9),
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
        # small tolerance so round figures in feet are not rejected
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

    # Split into two flights when risers exceed 12 (or for any bend design)
    r1 = math.ceil(risers / 2)
    r2 = risers - r1
    t1 = max(1, r1 - 1)
    t2 = max(1, r2 - 1)
    run1, run2 = t1 * tread_m, t2 * tread_m

    # Candidate 1: Straight (0 bends). Includes a mid-landing if risers > 12.
    straight_split = risers > MAX_RISERS_PER_FLIGHT
    if straight_split:
        straight_d = run1 + w + run2 + w
    else:
        t_straight = max(1, risers - 1)
        straight_d = t_straight * tread_m + w
    straight_w = w

    # Candidate 2: U-shaped / dog-legged (180° bend, 1 mid-landing)
    u_w = 2.0 * w + STAIR_GAP_M
    u_d = max(run1, run2) + w

    # Candidate 3: L-shaped (90° bend, 1 corner landing)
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
        # Outside: prefer narrow straight run; bend only if straight length won't fit
        order = ("straight", "l_shape", "u_shape")
        shape = next((s for s in order if fits_map[s]), "u_shape" if avail_wid_m >= u_w * 0.85 else "straight")
    else:
        # Inside: prefer compact dog-legged U-shape; fall back to L-shape or straight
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
    else:  # l_shape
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


def choose_outside_stair(inp, U, V, rise_m, stair_w, sb_left, sb_right, sb_rear):
    """Decide whether an exterior stair fits inside setbacks or needs an outer bay."""
    prefer = inp["stair_shape"]
    max_sb = max(sb_left, sb_right)
    straight_spec = stair_geometry(rise_m, stair_w, V, stair_w, prefer="straight", is_exterior=True)
    l_spec = stair_geometry(rise_m, stair_w, V + sb_rear, U + max_sb, prefer="l_shape", is_exterior=True)
    u_w = 2.0 * stair_w + STAIR_GAP_M
    u_spec = stair_geometry(rise_m, stair_w, V, u_w, prefer="u_shape", is_exterior=True)

    run1 = l_spec["flights"][0]["length_m"]
    run2 = l_spec["flights"][1]["length_m"]
    can_l_setback = (
        max_sb >= stair_w - 1e-6 and sb_rear >= stair_w - 1e-6
        and V >= run1 - 1e-6 and U >= run2 - 1e-6
    )
    can_straight_sb = (max_sb >= stair_w - 1e-6 and straight_spec["fits"])
    can_u_sb = (max_sb >= u_w - 1e-6 and u_spec["fits"])

    def bay_result(shape_pref):
        raw_spec = stair_geometry(rise_m, stair_w, V, U * 0.45, prefer=shape_pref, is_exterior=True)
        pad = min(raw_spec["footprint_w_m"], U * 0.45)
        spec = stair_geometry(rise_m, stair_w, V, pad, prefer=raw_spec["shape"], is_exterior=True)
        if not spec["warning"]:
            spec = dict(spec)
            spec["warning"] = (
                f"Side setback ({max_sb:.2f} m) is narrower than the outside stair ({pad:.2f} m); "
                f"stair is placed in an attached exterior bay inside the buildable zone."
            )
        return {"mode": "bay", "spec": spec, "pad_m": pad, "req_sb_m": pad}

    if prefer == "straight":
        if can_straight_sb:
            return {"mode": "setback_straight", "spec": straight_spec, "pad_m": 0.0, "req_sb_m": stair_w}
        return bay_result("straight")

    if prefer == "l_shape":
        if can_l_setback:
            return {"mode": "setback_l", "spec": l_spec, "pad_m": 0.0, "req_sb_m": stair_w}
        return bay_result("l_shape")

    if prefer == "u_shape":
        if can_u_sb:
            return {"mode": "setback_u", "spec": u_spec, "pad_m": 0.0, "req_sb_m": u_w}
        return bay_result("u_shape")

    # "auto": stay inside setbacks whenever possible before carving buildable width
    if can_straight_sb:
        return {"mode": "setback_straight", "spec": straight_spec, "pad_m": 0.0, "req_sb_m": stair_w}
    if can_l_setback:
        return {"mode": "setback_l", "spec": l_spec, "pad_m": 0.0, "req_sb_m": stair_w}
    if can_u_sb:
        return {"mode": "setback_u", "spec": u_spec, "pad_m": 0.0, "req_sb_m": u_w}
    return bay_result("auto")


def make_stair_dict(floor_num, u0, u1, v0, v1, col, location, role, spec,
                    in_setback=False, exterior_side=None, stair_leg=None):
    """Build a room dict for a staircase keeping type='staircase' for compatibility."""
    d = {
        "type": "staircase",
        "floor": floor_num,
        "u0": u0, "u1": u1, "v0": v0, "v1": v1,
        "col": col,
        "is_exterior": (location == "outside"),
        "stair_location": location,        # "inside" | "outside"
        "stair_role": role,                # "main" | "main_arrival" | "terrace" | "main_and_terrace"
        "stair_shape": spec["shape"],      # "straight" | "u_shape" | "l_shape"
        "stair_bends": spec["bends"],      # 0 or 1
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
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    rise_m = inp["wall_height"] * k
    stair_w = inp["stair_width"] * k
    sb_left = inp["setback_left"] * k
    sb_right = inp["setback_right"] * k
    sb_rear = inp["setback_rear"] * k

    floors = program(inp)
    n_floors = len(floors)

    main_loc = inp["stair_main_location"] if n_floors > 1 else "none"
    terrace_loc = inp["stair_terrace_location"]

    needs_in_main = (main_loc == "inside")
    needs_out_main = (main_loc == "outside")
    needs_in_terrace = (terrace_loc == "inside")
    needs_out_terrace = (terrace_loc == "outside")

    ext_plan = None
    ext_pad = 0.0
    if needs_out_main or needs_out_terrace:
        ext_plan = choose_outside_stair(inp, U, V, rise_m, stair_w, sb_left, sb_right, sb_rear)
        ext_pad = ext_plan["pad_m"]

    u_lo = ext_pad
    inner_U = U - u_lo
    corr = min(1.2, max(0.9, inner_U * 0.12), inner_U * 0.3)
    if plan.startswith("open"):
        corr = 0.0
        left = u_lo + (inner_U * ratio if inner_U >= 4.2 else inner_U)
        spans = [(u_lo, left), (left, U)] if inner_U >= 4.2 else [(u_lo, U)]
        hall = (left, left)
    elif plan != "side":
        left = u_lo + (inner_U - corr) * ratio
        spans, hall = [(u_lo, left), (left + corr, U)], (left, left + corr)
    else:
        spans, hall = [(u_lo + corr, U)], (u_lo, u_lo + corr)
    n_cols = len(spans)

    col0_w = spans[0][1] - spans[0][0]
    in_spec = None
    if needs_in_main or needs_in_terrace:
        in_spec = stair_geometry(rise_m, stair_w, V * 0.45, col0_w,
                                 prefer=inp["stair_shape"], is_exterior=False)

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
        stair_d = min(in_spec["footprint_d_m"], V * 0.45) if in_role else 0.0
        start = 0.0
        if plan.endswith("hall") and fi == 0:
            types = list(types)
            bays = types.count("garage")
            start = 4.5 if bays else min(4.5, max(3.0, V * 0.25))
            types.remove("living_room")
            types = [t for t in types if t != "garage"]
            bay_w = 3.0 if (not bays or 3.0 * bays <= inner_U - 1.5) else inner_U / (bays + 1)
            for i in range(bays):
                rooms.append({"type": "garage", "floor": 1,
                              "u0": u_lo + bay_w * i, "u1": u_lo + bay_w * (i + 1),
                              "v0": 0.0, "v1": start, "col": None})
            rooms.append({"type": "living_room", "floor": 1,
                          "u0": u_lo + bay_w * bays, "u1": U,
                          "v0": 0.0, "v1": start, "col": None, "hall": hall})
        cols = split_columns(types, stair_d, n_cols)
        day = [t for t in types if ROOMS[t][4] <= 4]
        night = [t for t in types if ROOMS[t][4] > 4]
        if zoned and n_cols == 2 and day and night:
            cols = [night, day]
        for ci, col in enumerate(cols):
            def order(t):
                k_ord = ROOMS[t][4]
                if (flip_public and t in PUBLIC) or (flip_private and k_ord >= 5):
                    k_ord = {True: 4, False: 16}[t in PUBLIC] - k_ord
                return k_ord
            col.sort(key=order)
            u0, u1 = spans[ci]
            placed, squeezed = stack(col, V - start - (stair_d if ci == 0 else 0.0))
            placed = [(t, a + start, b + start) for t, a, b in placed]
            tight |= squeezed
            for t, v0, v1 in placed:
                rooms.append({"type": t, "floor": fi + 1, "u0": u0, "u1": u1,
                              "v0": v0, "v1": v1, "col": ci})
            if ci == 0 and in_role:
                rooms.append(make_stair_dict(
                    fi + 1, u0, u1, V - stair_d, V, ci,
                    location="inside", role=in_role, spec=in_spec,
                ))
        if corr:
            rooms.append({"type": "corridor", "floor": fi + 1, "u0": hall[0], "u1": hall[1],
                          "v0": start, "v1": V, "col": None})

        # Exterior bay inside [0, ext_pad] (mirrors cleanly with the house)
        if ext_plan and ext_plan["mode"] == "bay":
            ext_role = role_for(fi, is_inside=False)
            if ext_role:
                ext_d = min(V, ext_plan["spec"]["footprint_d_m"])
                rooms.append(make_stair_dict(
                    fi + 1, 0.0, ext_pad, 0.0, ext_d, None,
                    location="outside", role=ext_role, spec=ext_plan["spec"],
                    in_setback=False, exterior_side="left",
                ))
                tight |= not ext_plan["spec"]["fits"]

    if mirror:
        for r in rooms:
            r["u0"], r["u1"] = U - r["u1"], U - r["u0"]
            if "hall" in r:
                r["hall"] = (U - r["hall"][1], U - r["hall"][0])
            if r.get("exterior_side") == "left":
                r["exterior_side"] = "right"

    # Record enclosed building bounds after mirror (used by openings and connect_rooms)
    indoor = [r for r in rooms if not r.get("is_exterior")]
    in_u0 = min(r["u0"] for r in indoor)
    in_u1 = max(r["u1"] for r in indoor)

    # Exterior stairs that fit inside the setbacks (attached after mirror using exact side clearance)
    if ext_plan and ext_plan["mode"] != "bay":
        req = ext_plan["req_sb_m"]
        mode = ext_plan["mode"]
        spec = ext_plan["spec"]
        if mirror and sb_right >= req - 1e-6:
            side = "right"
        elif sb_left >= req - 1e-6:
            side = "left"
        else:
            side = "right"

        for fi in range(n_floors):
            ext_role = role_for(fi, is_inside=False)
            if not ext_role:
                continue
            if mode == "setback_l":
                run1 = spec["flights"][0]["length_m"]
                run2 = spec["flights"][1]["length_m"]
                if side == "left":
                    rooms.append(make_stair_dict(
                        fi + 1, -stair_w, 0.0, V - run1, V + stair_w, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=True, exterior_side=side, stair_leg=1,
                    ))
                    rooms.append(make_stair_dict(
                        fi + 1, 0.0, run2, V, V + stair_w, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=True, exterior_side=side, stair_leg=2,
                    ))
                else:
                    rooms.append(make_stair_dict(
                        fi + 1, U, U + stair_w, V - run1, V + stair_w, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=True, exterior_side=side, stair_leg=1,
                    ))
                    rooms.append(make_stair_dict(
                        fi + 1, U - run2, U, V, V + stair_w, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=True, exterior_side=side, stair_leg=2,
                    ))
            else:
                fw = spec["footprint_w_m"]
                fd = min(V, spec["footprint_d_m"])
                u0, u1 = (-fw, 0.0) if side == "left" else (U, U + fw)
                rooms.append(make_stair_dict(
                    fi + 1, u0, u1, 0.0, fd, None,
                    location="outside", role=ext_role, spec=spec,
                    in_setback=True, exterior_side=side,
                ))
            tight |= not spec["fits"]

    for r in rooms:
        r["in_u0"] = in_u0
        r["in_u1"] = in_u1

    if plan.startswith("open"):
        connect_rooms(rooms, U, V, in_u0, in_u1)
    return rooms, tight


def connect_rooms(rooms, U, V, in_u0=0.0, in_u1=None):
    """Without a corridor, join rooms through shared walls, preferring to walk through
    living spaces rather than bedrooms or bathrooms."""
    if in_u1 is None:
        in_u1 = U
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

    def door(room, p, q, width):
        length = math.dist(p, q)
        width = min(width, length - 0.1)
        ends = [tuple(x + (y - x) * f for x, y in zip(p, q))
                for f in ((length - width) / 2 / length, (length + width) / 2 / length)]
        room.setdefault("extra", []).append(("door", ends[0], ends[1], 2.1, 0.0))

    for floor in sorted({r["floor"] for r in rooms}):
        here = [r for r in rooms if r["floor"] == floor]
        indoor = [r for r in here if r["type"] != "garage" and not r.get("is_exterior")]
        for r in here:
            r["open"] = True

        if floor == 1:
            usable = list(indoor)
        else:
            usable = [
                r for r in here
                if r["type"] != "garage"
                and r.get("stair_leg") != 2
                and not (r.get("is_exterior") and r.get("stair_role") == "terrace")
            ]
        if not usable:
            continue

        if floor == 1:
            rank = ["living_room", "dining", "kitchen"]
            root = min(usable, key=lambda r: (rank.index(r["type"]) if r["type"] in rank else 9, r["v0"]))
            if root["v0"] < 1e-6:
                door(root, (root["u0"], 0.0), (root["u1"], 0.0), 1.1)
            else:
                edge = in_u0 if abs(root["u0"] - in_u0) < 1e-6 else in_u1
                door(root, (edge, root["v0"]), (edge, root["v1"]), 1.1)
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
                door(room, *wall, 0.75 if room["type"] == "bathroom" else 0.9)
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

        # Add an access door between the top floor and a separate exterior terrace stair
        for ext in [r for r in here if r.get("is_exterior") and r.get("stair_role") == "terrace"
                    and r.get("stair_leg") != 2 and id(r) != id(root)]:
            cands = [(cost.get(r["type"], 50), shared(ext, r), r) for r in indoor if shared(ext, r)]
            if cands:
                cands.sort(key=lambda x: x[0])
                door(ext, *cands[0][1], 0.9)
                ext["to"] = cands[0][2]["type"]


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


def stair_plan_details(r, inp, box, in_u0, in_u1, k):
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

    # L-shape split into two separate setback legs
    if leg == 1:
        corner_v = v1 - w
        landings.append(poly(u0, corner_v, u1, v1))
        t1 = flights[0]["treads"] if flights else 8
        treads.extend(treads_v(u0, u1, v0, corner_v, t1))
        umid = (u0 + u1) / 2
        turn_u = (u1 - 0.08) if side == "left" else (u0 + 0.08)
        arrow = [wpt(umid, v0 + min(0.2, (corner_v - v0) * 0.15)),
                 wpt(umid, corner_v + w / 2),
                 wpt(turn_u, corner_v + w / 2)]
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

    # Anchor steps flush against the corridor side when the stair room is wider than the stair
    fw = r.get("footprint_w_m", rw)
    if not r.get("is_exterior") and rw > fw + 0.05:
        if abs(u0 - in_u0) < 1e-6 and u1 < in_u1 - 1e-6:
            su0, su1 = u1 - fw, u1
        elif abs(u1 - in_u1) < 1e-6 and u0 > in_u0 + 1e-6:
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
            turn_right = (abs(u0 - in_u0) < 1e-6 and u1 < in_u1 - 1e-6)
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
    else:  # straight (with mid-landing when split into 2 aligned flights)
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


def openings(r, inp, U, V, k, in_u0=0.0, in_u1=None):
    """Doors and windows as (kind, (u, v) start, (u, v) end, height, sill) in metres."""
    if in_u1 is None:
        in_u1 = U
    out = []
    u0, u1, v0, v1, t = r["u0"], r["u1"], r["v0"], r["v1"], r["type"]
    wall_h = inp["wall_height"] * k
    door_h = min(2.1, wall_h - 0.2)

    def add(kind, side, width, height, sill=0.0):
        along_u = side in ("front", "back")
        a, b = (u0, u1) if along_u else (v0, v1)
        width = min(width, (b - a) * 0.8)
        s = (a + b - width) / 2
        fixed = {"front": v0, "back": v1, "left": u0, "right": u1}[side]
        p, q = ((s, fixed), (s + width, fixed)) if along_u else ((fixed, s), (fixed, s + width))
        out.append((kind, p, q, height, sill))

    if t == "staircase" and r.get("is_exterior"):
        # Exterior stairs have no enclosed windows; only leg 1 / single rect gets an entry door.
        if r.get("stair_leg") == 2:
            return out
        entry_w = min(0.95, r.get("stair_width_m", STAIR_WIDTH_M))
        add("door", "front", entry_w, door_h)
        if r.get("floor", 1) > 1 and not r.get("open"):
            house_side = "right" if r.get("exterior_side") == "left" else "left"
            add("door", house_side, min(0.9, entry_w), door_h)
        return out

    if t == "corridor":
        if r["floor"] == 1 and v0 < 1e-6:
            add("door", "front", 1.1, door_h)
        return out
    if t == "garage":
        if v0 < 1e-6:
            add("door", "front", 2.7, door_h)
        return out
    if "hall" in r:  # entrance from the road, then through to the corridor behind
        add("door", "front", 1.1, door_h)
        mid = (r["hall"][0] + r["hall"][1]) / 2
        out.append(("door", (mid - 0.45, v1), (mid + 0.45, v1), door_h, 0.0))
        for side, edge in (("left", u0 <= in_u0 + 1e-6), ("right", u1 >= in_u1 - 1e-6)):
            if edge:
                add("window", side, 1.8, min(1.2, wall_h - 0.9), 0.9)
        return out
    # the wall shared with the corridor (no-corridor plans add doors separately)
    inner = "right" if (abs(u0 - in_u0) < 1e-6 and u1 < in_u1 - 1e-6) else "left"
    if not r.get("open"):
        add("door", inner, 0.75 if t == "bathroom" else 0.9, door_h)
    if t == "balcony":
        return out

    width = {"bathroom": 0.6, "staircase": 1.0}.get(t, 1.5)
    width *= {"modern": 1.15, "traditional": 1.0, "minimalist": 0.95, "tropical": 1.25}[inp["architectural_style"]]
    outer = []
    if u0 <= in_u0 + 1e-6:
        outer.append("left")
    if u1 >= in_u1 - 1e-6:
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
        add("window", side, width * factor, min(0.6 if t == "bathroom" else 1.2, wall_h - sill), sill)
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
    in_u0 = local[0].get("in_u0", 0.0) if local else 0.0
    in_u1 = local[0].get("in_u1", U) if local else U

    def q(metres):
        return round(metres / k, 3)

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
            room["stair_draw"] = stair_plan_details(r, inp, box, in_u0, in_u1, k)

        base_ops = openings(r, inp, U, V, k, in_u0, in_u1)
        extra_ops = r.get("extra", [])
        all_ops = [(op, False) for op in base_ops] + [(op, True) for op in extra_ops]
        for (kind, p, s, height, sill), is_extra in all_ops:
            outside = (
                (abs(p[0] - s[0]) < 1e-6 and min(abs(p[0] - in_u0), abs(p[0] - in_u1)) < 1e-6)
                or (abs(p[1] - s[1]) < 1e-6 and min(abs(p[1]), abs(p[1] - V)) < 1e-6)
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
                    item["connects_to"] = "corridor"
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
    notes = climate_notes(inp)
    if sloped:
        notes.append("Step the foundation along the slope and add perimeter drainage.")
    roof = {"rainy": "Pitched Gable Roof (30 deg slope)", "humid": "Ventilated Sloped Roof",
            "cold": "Insulated Steep Roof", "hot": "Flat Cool Roof with Parapet & Insulation"}
    ext_stair_area = round(sum(r["area"] for r in rooms if r.get("is_exterior")), 2)
    total_area = round(sum(r["area"] for r in rooms), 2)
    summary.update(
        location=inp["location"] or "Unspecified",
        plot_area=round(inp["plot_width"] * inp["plot_length"], 2),
        buildable_width=round(bw, 2), buildable_length=round(bl, 2),
        buildable_area=round(bw * bl, 2),
        indoor_built_area=round(total_area - ext_stair_area, 2),
        exterior_stair_area=ext_stair_area,
        total_built_area=total_area,
        floor_height=inp["wall_height"], vastu_preference=inp["vastu_preference"],
        foundation_type="Stepped Plinth & Retaining Wall" if sloped else "Reinforced Concrete Slab-on-Grade",
        roof_type=roof[inp["weather"]], climate_recommendations=notes, warnings=warnings)
    floor_area = summary["total_built_area"]
    through = sum(r.get("through", False) for r in local)
    if through:
        warnings.append("No corridor: some rooms are reached through a bedroom or bathroom.")
    unreachable = [r for r in local if r.get("open") and r["type"] != "garage"
                   and not r.get("is_exterior") and "to" not in r]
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
    score = (100 - 8 * through - 40 * bool(unreachable) - 25 * tight - 12 * unfit_stairs
             - 4 * len(small) - 6 * dark
             - 8 * sum(max(0, s - 1.6) for s in shapes) / max(len(shapes), 1)
             - 0.4 * max(0, summary["circulation_pct"] - 10) - (0 if near else 6)
             - 8 * sum(w.startswith("Vastu") for w in warnings))
    return {"score": max(0, round(score)), "summary": summary, "rooms": rooms}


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

    # Verify floor-to-floor and terrace staircases match requested inside/outside settings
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
    info = [
        f"Plot: {pw:g} × {pl:g} {unit}, facing {inp['facing']}",
        f"Location: {inp['location'] or 'not given'}",
        f"Terrain: {inp['terrain']} ({inp['slope_angle_deg']:g}°), climate: {inp['weather']}",
        f"Style: {inp['architectural_style']}, wall height {inp['wall_height']:g} {unit}",
        f"Setbacks F/R/L/R: {inp['setback_front']:g} / {inp['setback_rear']:g} / "
        f"{inp['setback_left']:g} / {inp['setback_right']:g} {unit}",
        f"Stairs: main={main_lbl}, terrace={inp['stair_terrace_location']}, "
        f"width={inp['stair_width']:.2f} {unit}, shape={inp['stair_shape']}",
    ]
    legend_y = top + 18 + len(info) * 17
    table_y = legend_y + 28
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

        # Draw stair treads, landings, bends, and UP arrow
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

    for i, row in enumerate(info):
        s.append(text(side_x, top + 12 + i * 17, row, 12))

    # Compact legend for inside vs outside staircases
    s.append(f'<rect x="{side_x:.1f}" y="{legend_y - 9:.1f}" width="16" height="11" '
             f'fill="{ROOMS["staircase"][1]}" stroke="#1e293b" stroke-width="1.4"/>')
    s.append(text(side_x + 22, legend_y, "Inside staircase", 11))
    s.append(f'<rect x="{side_x + 128:.1f}" y="{legend_y - 9:.1f}" width="16" height="11" '
             f'fill="{EXTERIOR_STAIR_FILL}" stroke="#334155" stroke-width="1.4" stroke-dasharray="4,2"/>')
    s.append(text(side_x + 150, legend_y, "Outside staircase", 11))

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
