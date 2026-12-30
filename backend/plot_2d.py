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
import copy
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

# Plots no wider AND no longer than this default to 0 corridors when legacy auto mode is used.
NO_CORRIDOR_MAX_WIDTH_M = 10.0
NO_CORRIDOR_MAX_LENGTH_M = 12.0

# Passage-proportion guardrails: corridors are circulation strips, never squarish rooms.
CORRIDOR_MIN_WIDTH_M = 0.85
CORRIDOR_MAX_WIDTH_M = 1.35
CORRIDOR_MIN_LENGTH_M = 1.5
CORRIDOR_MIN_ASPECT = 1.35

# Hard cap on total layouts (3 initially + 2 on a single "Show 2 more" click).
MAX_DESIGNS = 5

# Structural RCC pillar & pillar-free opening defaults (metres, Indian residential practice).
PILLAR_SIZE_M = 0.30
MAX_SPAN_M = 4.6            # economical residential RCC span (~15 ft)
MAX_ECON_SPAN_M = 5.4       # acceptable residential beam span before splitting into <2.6 m bays
MAX_CLEAR_SPAN_M = 6.5      # max clear beam span when no wall exists (avoids mid-room columns)
MIN_ECON_BAY_M = 2.6        # avoid chopping a ~5 m bay into two cramped ~2.5 m bays
MIN_GRID_GAP_M = 2.2        # min spacing between primary column lines (avoids overlapping isolated footings)
MIN_PILLAR_GAP_M = 1.1
MAX_CANTILEVER_M = 1.5      # max unsupported upper-floor perimeter overhang before transfer column
TIGHT_SETBACK_M = 0.9       # setbacks below ~3 ft require eccentric / strap-beam footings
OPENING_JAMB_M = 0.06
OPENING_GAP_M = 0.15
CORNER_NIB_M = 0.10
STRUCTURAL_DISCLAIMER = (
    "Conceptual RCC column layout (IS 456 / IS 1893 / IS 13920): verify column sizes, "
    "reinforcement, seismic zone, and footing design with a licensed structural engineer using a site soil report."
)


def column_section_m(n_floors):
    """Return rectangular RCC column (short_side_m, long_side_m) scaled by storey count."""
    return {
        1: (0.23, 0.30),  # 230 x 300 mm (9" x 12" single-storey baseline)
        2: (0.30, 0.38),  # 300 x 380 mm (12" x 15", IS 13920 ductile min width 300 mm)
        3: (0.30, 0.45),  # 300 x 450 mm (12" x 18")
        4: (0.30, 0.53),  # 300 x 530 mm (12" x 21")
    }.get(int(n_floors), (0.30, 0.60))  # 300 x 600 mm for 5+ floors

# Area per parked car (metres squared): each car requires approx 6 m^2.
CAR_AREA_M2 = 6.0

# Allowed (min, max) area ratio relative to reference bedroom area (room_area / ref_bedroom_area).
# User-specified bounds: living_room 1.0-2.5, kitchen 0.5-1.0, store <= 1.0, balcony 0.5-2.0.
# Remaining ratios reflect balanced residential proportions while allowing bedrooms of varied sizes.
ROOM_BED_RATIO = {
    "living_room":    (1.0, 2.5),
    "kitchen":        (0.5, 1.0),
    "store":          (0.15, 1.0),
    "balcony":        (0.5, 2.0),
    "dining":         (0.5, 1.2),
    "bathroom":       (0.22, 0.45),
    "study":          (0.5, 1.0),
    "dressing":       (0.15, 0.45),
    "garden":         (0.35, 2.0),
    "master_bedroom": (1.0, 1.5),
    "bedroom":        (0.7, 1.3),
}
DEFAULT_REF_BEDROOM_AREA_M2 = 12.0

# Per-floor integer count limits: field -> (default_f1, default_upper, min, max)
# Note: "corridors" is a circulation count per floor, not counted as a room.
FLOOR_ROOM_SPECS = {
    "bedrooms":       (3, 2, 0, 12),
    "bathrooms":      (2, 1, 0, 10),
    "living_rooms":   (1, 0, 0, 4),
    "kitchens":       (1, 0, 0, 3),
    "dining_rooms":   (1, 0, 0, 3),
    "balconies":      (1, 1, 0, 4),
    "study_rooms":    (0, 0, 0, 3),
    "store_rooms":    (0, 0, 0, 3),
    "parking_spaces": (1, 0, 0, 4),
    "corridors":      (1, 1, 0, 3),
}

# form id: (default, min, max)   (lengths: defaults, mins, and maxes are in metres)
NUMBERS = {
    "plot_width": (12, 3, None), "plot_length": (15, 3, None),
    "slope_angle_deg": (0, 0, 45),
    "bedrooms": (3, 0, 30), "bathrooms": (2, 0, 25), "floors": (1, 1, 5),
    "living_rooms": (1, 0, 12), "kitchens": (1, 0, 10), "parking_spaces": (1, 0, 4),
    "dining_rooms": (1, 0, 10), "balconies": (1, 0, 16),
    "study_rooms": (0, 0, 10), "store_rooms": (0, 0, 10), "corridors": (1, 0, 15),
    "setback_front": (DEFAULT_BUFFER_M, 0, None), "setback_rear": (DEFAULT_BUFFER_M, 0, None),
    "setback_left": (DEFAULT_BUFFER_M, 0, None), "setback_right": (DEFAULT_BUFFER_M, 0, None),
    "wall_height": (3.0, 2.4, None),
    "stair_width": (STAIR_WIDTH_M, 0.9, 2.5),
}
INTEGERS = {
    "bedrooms", "bathrooms", "floors", "living_rooms", "kitchens", "parking_spaces",
    "dining_rooms", "balconies", "study_rooms", "store_rooms", "corridors",
}
LENGTHS = {"plot_width", "plot_length", "setback_front", "setback_rear",
           "setback_left", "setback_right", "wall_height", "stair_width"}
CHOICES = {
    "unit": ("m", "ft"),
    "facing": ("north", "south", "east", "west"),
    "terrain": ("flat", "sloped"),
    "weather": ("hot", "humid", "cold", "rainy"),
    "architectural_style": ("modern", "traditional", "minimalist", "tropical"),
    "corridor_preference": ("auto", "yes", "no"),
    "stair_main_location": ("inside", "outside"),
    "stair_terrace_location": ("outside", "inside", "none"),
    "stair_shape": ("auto", "straight", "u_shape", "l_shape"),
}
CHECKS = {
    "dining_room": True, "has_balcony": True, "study_room": False,
    "has_garden": False, "vastu_preference": False,
}

# type: (label, fill, min depth in m, share of spare depth, front-to-back order)
ROOMS = {
    "garage": ("Parking", "#e2e8f0", 2.4, 2, 0),
    "garden": ("Garden", "#d9f99d", 2.0, 4, 0.5),
    "balcony": ("Balcony", "#dcfce7", 1.2, 2, 1),
    "living_room": ("Living Room", "#dbeafe", 3.0, 16, 2),
    "dining": ("Dining Room", "#ffedd5", 2.2, 9, 3),
    "kitchen": ("Kitchen", "#fef3c7", 2.2, 7, 4),
    "study": ("Study Room", "#fae8ff", 2.2, 6, 5),
    "bedroom": ("Bedroom", "#e0e7ff", 2.8, 12, 6),
    "bathroom": ("Bathroom", "#cffafe", 1.5, 3, 7),
    "dressing": ("Dressing", "#f3e8d8", 1.0, 1, 7),
    "master_bedroom": ("Master Bedroom", "#ede9fe", 2.8, 16, 8),
    "staircase": ("Staircase", "#f1f5f9", 3.4, 0, 9),
    "store": ("Store", "#eee7dc", 1.5, 2, 7),
    # a bedroom planned together with its attached bathroom; split after stacking
    "suite_bed": ("Bedroom", "#e0e7ff", 4.3, 15, 6),
    "suite_master": ("Master Bedroom", "#ede9fe", 4.3, 19, 8),
    "corridor": ("Corridor", "#f8fafc", 0, 0, 9),
}
EXTERIOR_STAIR_FILL = "#e0f2fe"
PUBLIC = {"living_room", "dining", "kitchen"}
MAIN_STAIR_ROLES = {"main", "main_arrival", "main_and_terrace"}
TERRACE_STAIR_ROLES = {"terrace", "main_and_terrace"}


# ---------------------------------------------------------------- inputs
def _bool_val(val, default):
    if val is None or val == "":
        return default
    return val.strip().lower() in ("true", "1", "yes", "on") if isinstance(val, str) else bool(val)


def _int_val(val, default, lo, hi, label):
    v = float(default) if val in (None, "") else float(val)
    if not math.isfinite(v) or v < lo or (hi is not None and v > hi):
        limit = f"at least {lo}" + (f" and at most {hi}" if hi is not None else "")
        raise ValueError(f"{label} must be {limit}, got {v}")
    if v != int(v):
        raise ValueError(f"{label} must be a whole number, got {v}")
    return int(v)


def _legacy_to_floor_configs(out, corridors_explicit=False):
    """Distribute aggregate totals into per-floor configs when floor_configs is not supplied."""
    n = out["floors"]
    k = FT_TO_M if out["unit"] == "ft" else 1.0
    small_plot = (out["plot_width"] * k <= NO_CORRIDOR_MAX_WIDTH_M + 0.01
                  and out["plot_length"] * k <= NO_CORRIDOR_MAX_LENGTH_M + 0.01)
    if corridors_explicit:
        base_c, rem_c = divmod(min(out["corridors"], 3 * n), n)
        floor_corrs = [min(3, base_c + (1 if f < rem_c else 0)) for f in range(n)]
    elif out.get("corridor_preference") == "no":
        floor_corrs = [0] * n
    elif out.get("corridor_preference") == "auto" and small_plot:
        floor_corrs = [0] * n
    else:
        floor_corrs = [1] * n
    cfgs = [
        {"floor": f + 1, "bedrooms": 0, "bathrooms": 0, "living_rooms": 0, "kitchens": 0,
         "dining_rooms": 0, "balconies": 0, "study_rooms": 0, "store_rooms": 0,
         "parking_spaces": 0, "corridors": floor_corrs[f]}
        for f in range(n)
    ]
    cfgs[0]["parking_spaces"] = out["parking_spaces"]
    cfgs[0]["living_rooms"] = out["living_rooms"]
    cfgs[0]["kitchens"] = out["kitchens"]
    cfgs[0]["dining_rooms"] = out["dining_rooms"]

    upper = list(range(1, n)) or [0]

    def load(i):
        c = cfgs[i]
        return (c["parking_spaces"] * 4.5 + c["living_rooms"] * 3.0 + c["kitchens"] * 2.2
                + c["dining_rooms"] * 2.2 + c["bedrooms"] * 2.8 + c["study_rooms"] * 2.2
                + c["store_rooms"] * 1.5 + c["balconies"] * 1.2 + c["bathrooms"] * 1.5)

    for _ in range(out["bedrooms"]):
        f = min(upper, key=lambda i: (load(i), i))
        cfgs[f]["bedrooms"] += 1
    for _ in range(out["study_rooms"]):
        f = min(upper, key=lambda i: (load(i), i))
        cfgs[f]["study_rooms"] += 1
    for _ in range(out["store_rooms"]):
        f = min(range(n), key=lambda i: (load(i), i))
        cfgs[f]["store_rooms"] += 1
    rem_bal = out["balconies"]
    for f in reversed(range(n)):
        give = min(rem_bal, 4)
        cfgs[f]["balconies"] += give
        rem_bal -= give
    rem_bath = out["bathrooms"]
    for f in range(n):
        if rem_bath <= 0:
            break
        cfgs[f]["bathrooms"] += 1
        rem_bath -= 1
    while rem_bath > 0:
        f = max(range(n), key=lambda i: (cfgs[i]["bedrooms"] - cfgs[i]["bathrooms"], cfgs[i]["bedrooms"], -i))
        cfgs[f]["bathrooms"] += 1
        rem_bath -= 1
    return cfgs


def read_inputs(raw):
    """Apply the same defaults, options and limits as index.html (supports per-floor floor_configs and legacy inputs)."""
    raw = dict(raw or {})
    for side, val in (raw.pop("setbacks", None) or {}).items():
        raw.setdefault(f"setback_{side}", val)
    out = {}
    for key, options in CHOICES.items():
        val = str(raw.get(key) or options[0]).strip().lower()
        if val not in options:
            raise ValueError(f"{key} must be one of {options}, got {val!r}")
        out[key] = val

    if raw.get("parking_spaces") in (None, "") and raw.get("cars_to_park") not in (None, ""):
        raw["parking_spaces"] = raw["cars_to_park"]

    for bool_k, int_k, default_b in (
        ("dining_room", "dining_rooms", True),
        ("has_balcony", "balconies", True),
        ("study_room", "study_rooms", False),
    ):
        if raw.get(int_k) in (None, "") and bool_k in raw:
            raw[int_k] = 1 if _bool_val(raw.get(bool_k), default_b) else 0

    raw_fcs = raw.get("floor_configs")
    if isinstance(raw_fcs, list) and len(raw_fcs) > 0 and raw.get("floors") in (None, ""):
        raw["floors"] = len(raw_fcs)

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

    if out["terrain"] == "flat":
        out["slope_angle_deg"] = 0.0
    for key, default in CHECKS.items():
        out[key] = _bool_val(raw.get(key), default)

    corridors_explicit = raw.get("corridors") not in (None, "")
    k_in = FT_TO_M if out["unit"] == "ft" else 1.0
    small_in = (out["plot_width"] * k_in <= NO_CORRIDOR_MAX_WIDTH_M + 0.01
                and out["plot_length"] * k_in <= NO_CORRIDOR_MAX_LENGTH_M + 0.01)

    if isinstance(raw_fcs, list) and len(raw_fcs) > 0:
        cfgs = []
        for idx in range(out["floors"]):
            src_fc = raw_fcs[idx] if idx < len(raw_fcs) and isinstance(raw_fcs[idx], dict) else {}
            fc = {"floor": idx + 1}
            for fkey, (d_f1, d_up, lo, hi) in FLOOR_ROOM_SPECS.items():
                if fkey == "parking_spaces" and idx > 0:
                    fc[fkey] = 0
                    continue
                if fkey == "parking_spaces" and src_fc.get("cars_to_park") not in (None, ""):
                    fc[fkey] = _int_val(src_fc["cars_to_park"], 0, lo, hi, f"Floor {idx + 1} cars_to_park")
                elif fkey in src_fc and src_fc[fkey] not in (None, ""):
                    fc[fkey] = _int_val(src_fc[fkey], 0, lo, hi, f"Floor {idx + 1} {fkey}")
                elif fkey == "corridors":
                    if out["corridor_preference"] == "no" or (out["corridor_preference"] == "auto" and small_in):
                        fc[fkey] = 0
                    else:
                        fc[fkey] = d_f1 if idx == 0 else d_up
                elif fkey == "dining_rooms" and "dining_room" in src_fc:
                    fc[fkey] = 1 if _bool_val(src_fc["dining_room"], False) else 0
                elif fkey == "balconies" and "has_balcony" in src_fc:
                    fc[fkey] = 1 if _bool_val(src_fc["has_balcony"], False) else 0
                elif fkey == "study_rooms" and "study_room" in src_fc:
                    fc[fkey] = 1 if _bool_val(src_fc["study_room"], False) else 0
                else:
                    fc[fkey] = d_f1 if idx == 0 else d_up
            cfgs.append(fc)
        out["floor_configs"] = cfgs
        for fkey in FLOOR_ROOM_SPECS:
            out[fkey] = sum(fc[fkey] for fc in cfgs)
    else:
        out["floor_configs"] = _legacy_to_floor_configs(out, corridors_explicit=corridors_explicit)
        out["corridors"] = sum(fc["corridors"] for fc in out["floor_configs"])

    out["corridor_preference"] = "no" if out["corridors"] == 0 else "yes"
    out["cars_to_park"] = out["parking_spaces"]
    for fc in out["floor_configs"]:
        fc["cars_to_park"] = fc["parking_spaces"]
    out["dining_room"] = out["dining_rooms"] > 0
    out["has_balcony"] = out["balconies"] > 0
    out["study_room"] = out["study_rooms"] > 0

    room_only_keys = [k for k in FLOOR_ROOM_SPECS if k != "corridors"]
    for fc in out["floor_configs"]:
        f_total = sum(fc[k] for k in room_only_keys) + (1 if (fc["floor"] == 1 and out["has_garden"]) else 0)
        if f_total == 0:
            raise ValueError(f"Floor {fc['floor']} has no rooms selected. Add at least one room to every floor.")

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
    """Room types per floor built directly from inp['floor_configs'].
    On each floor with bedrooms, unless all_attached, 1 bathroom is common and
    remaining bathrooms (up to bedroom count) are attached suites (master first)."""
    floors = []
    master_assigned = False
    for fc in inp["floor_configs"]:
        f_rooms = []
        if fc["floor"] == 1 and fc["parking_spaces"] > 0:
            f_rooms.append("garage")
        f_rooms += ["living_room"] * fc["living_rooms"]
        f_rooms += ["dining"] * fc["dining_rooms"]
        f_rooms += ["kitchen"] * fc["kitchens"]
        f_rooms += ["study"] * fc["study_rooms"]
        f_rooms += ["store"] * fc["store_rooms"]
        f_rooms += ["balcony"] * fc["balconies"]

        beds = fc["bedrooms"]
        baths = fc["bathrooms"]
        if beds == 0:
            f_rooms += ["bathroom"] * baths
        else:
            if all_attached:
                attached = min(beds, baths)
                commons = baths - attached
            else:
                commons = 1 if baths >= 1 else 0
                attached = min(beds, max(0, baths - commons))
                commons += max(0, baths - commons - attached)
            for i in range(beds):
                is_master = (not master_assigned)
                master_assigned = True
                if i < attached:
                    f_rooms.append("suite_master" if is_master else "suite_bed")
                else:
                    f_rooms.append("master_bedroom" if is_master else "bedroom")
            f_rooms += ["bathroom"] * commons
        floors.append(f_rooms)
    return floors


def estimate_ref_bedroom_area(inp, U, V):
    """Estimate a realistic reference bedroom area (m²) for the building before stacking."""
    floors = program(inp)
    corr = min(1.2, max(0.9, U * 0.12))
    net_floor = max(9.0, (U - corr) * V)
    bed_ests = []
    for types in floors:
        beds_on_f = [t for t in types if "bed" in t or "master" in t]
        if not beds_on_f:
            continue
        non_bed_share = sum(
            ROOMS[t][2] * max(2.2, (U - corr) / 2.0) * (1.25 if t in ("living_room", "garage") else 1.0)
            for t in types if t not in beds_on_f
        )
        stair_area = 9.0 if (inp["floors"] > 1 or inp["stair_terrace_location"] != "none") else 0.0
        avail_for_beds = max(len(beds_on_f) * 9.0, net_floor - stair_area - non_bed_share)
        suite_count = sum(t.startswith("suite_") for t in beds_on_f)
        avail_for_beds = max(len(beds_on_f) * 9.0, avail_for_beds - suite_count * 4.5)
        bed_ests.append(avail_for_beds / len(beds_on_f))
    if bed_ests:
        return max(9.0, min(28.0, sum(bed_ests) / len(bed_ests)))
    return DEFAULT_REF_BEDROOM_AREA_M2


def split_columns(types, stair_depth, n_cols):
    """Largest rooms first, each into the currently shortest column."""
    cols = [[] for _ in range(n_cols)]
    used = [stair_depth] + [0.0] * (n_cols - 1)
    for t in sorted(types, key=lambda t: -ROOMS[t][2]):
        i = used.index(min(used))
        cols[i].append(t)
        used[i] += ROOMS[t][2]
    return cols


def _garage_target_depth(cars, col_width):
    """Compute realistic parking depth (m) for `cars` at ~6 m^2 per car."""
    if not cars or cars <= 0:
        return 2.4
    target_area = CAR_AREA_M2 * cars
    if not col_width or col_width <= 0.5:
        return max(2.4, min(4.5, math.sqrt(target_area * 1.1)))
    raw_d = target_area / col_width
    if raw_d >= 2.2:
        return min(4.8, raw_d)
    return max(2.4, min(4.5, math.sqrt(target_area * 1.15)))


def stack(types, depth, col_width=None, ref_bed_area=None, standalone_hall=False, cars=1, gar_w_hint=None):
    """Divide a column's depth between its rooms: minimums first, then ratio-capped
    water-filling biased toward square bedrooms and ~6 m^2/car parking."""
    if not types:
        return [], False
    base_types = ["balcony" if t in ("balcony_front", "balcony_back") else t for t in types]

    def room_min_d(t):
        if t == "garage":
            return _garage_target_depth(cars, gar_w_hint or col_width)
        return ROOMS[t][2]

    min_list = [room_min_d(t) for t in base_types]
    mins = sum(min_list)
    weights_list = []
    bed_seen = 0
    for t in base_types:
        w = float(ROOMS[t][3])
        if t in ("bedroom", "suite_bed"):
            w *= (1.12 if bed_seen == 0 else (0.96 if bed_seen == 1 else 0.88))
            bed_seen += 1
        weights_list.append(max(w, 0.5))
    weights = sum(weights_list)
    fixed = sum(md for t, md in zip(base_types, min_list) if t == "bathroom")
    if mins > depth and fixed < depth and fixed < mins:
        sizes = [md if t == "bathroom" else (depth - fixed) * md / (mins - fixed)
                 for t, md in zip(base_types, min_list)]
    elif mins > depth:
        sizes = [depth * md / mins for md in min_list]
    elif col_width and col_width > 0.5 and ref_bed_area and ref_bed_area > 0:
        sizes = list(min_list)
        soft_mins, max_ds = [], []
        for t, md in zip(base_types, sizes):
            if t == "garage":
                gar_d = _garage_target_depth(cars, gar_w_hint or col_width)
                soft_mins.append(gar_d)
                max_ds.append(min(gar_d * 1.15, max(gar_d + 0.3, (CAR_AREA_M2 * max(1, cars) * 1.2) / col_width)))
                continue
            if t == "suite_master":
                lo_r, hi_r = 1.25, 1.95
                sq_d = col_width + 1.65
            elif t == "suite_bed":
                lo_r, hi_r = 1.0, 1.65
                sq_d = col_width + 1.60
            elif t in ("bedroom", "master_bedroom"):
                lo_r, hi_r = ROOM_BED_RATIO[t]
                sq_d = col_width
            elif standalone_hall and t == "living_room":
                lo_r, hi_r = 1.0, 20.0
                sq_d = md
            else:
                lo_r, hi_r = ROOM_BED_RATIO.get(t, (0.0, 10.0))
                sq_d = md
            r_min = max(md, lo_r * ref_bed_area / col_width)
            r_max = max(md, hi_r * ref_bed_area / col_width)
            if t in ("bedroom", "master_bedroom", "suite_bed", "suite_master"):
                target_sq = max(r_min, min(r_max, sq_d))
                soft_mins.append(target_sq)
                sq_cap = max(r_min, (col_width * 1.22) + (1.65 if t.startswith("suite_") else 0.0))
                max_ds.append(max(target_sq, min(r_max, sq_cap)))
            else:
                soft_mins.append(r_min)
                max_ds.append(r_max)

        spare = depth - sum(sizes)
        if spare > 1e-6:
            needs = [max(0.0, sm - s) for sm, s in zip(soft_mins, sizes)]
            tot_need = sum(needs)
            if tot_need > 1e-6:
                take = min(spare, tot_need)
                for i in range(len(sizes)):
                    sizes[i] += take * needs[i] / tot_need
                spare -= take

        for _ in range(len(sizes) + 2):
            if spare <= 1e-6:
                break
            open_idx = [i for i in range(len(sizes)) if sizes[i] < max_ds[i] - 1e-6]
            if not open_idx:
                break
            w_sum = sum(weights_list[i] for i in open_idx)
            used = 0.0
            for i in open_idx:
                add = min(max_ds[i] - sizes[i], spare * weights_list[i] / w_sum)
                sizes[i] += add
                used += add
            spare -= used
            if used <= 1e-9:
                break

        if spare > 1e-6:
            flex = [i for i, t in enumerate(base_types)
                    if t in ("living_room", "dining", "garden", "master_bedroom", "suite_master", "bedroom", "suite_bed")]
            targets = flex if flex else [i for i, t in enumerate(base_types) if t != "garage"] or list(range(len(sizes)))
            w_sum = sum(weights_list[i] for i in targets)
            for i in targets:
                sizes[i] += spare * weights_list[i] / w_sum
    else:
        sizes = [md + (depth - mins) * w / weights for md, w in zip(min_list, weights_list)]

    v, out = 0.0, []
    for t, s in zip(base_types, sizes):
        out.append((t, v, v + s))
        v += s
    return out, mins > depth + 1e-9


def stack_around_notch(types, v_start, v_end, u0, u1, notch_u0, v_cut, notch_at="front",
                       ref_bed_area=None, standalone_hall=False, cars=1, gar_w_hint=None):
    """Stack column rooms across [v_start, v_end] with a clean step at v_cut so rooms
    beside the stair tuck into [notch_u0, u1] and rooms clear of the stair expand to [u0, u1],
    eliminating dead strips inside the 1 ft plot buffer."""
    if not types or v_end <= v_start + 1e-6:
        return [], False

    depth = v_end - v_start
    if notch_at == "front":
        if v_cut <= v_start + 1e-6:
            placed, sq = stack(types, depth, col_width=(u1 - u0), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
            return [(t, u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        if v_cut >= v_end - 1e-6 or len(types) == 1:
            placed, sq = stack(types, depth, col_width=(u1 - notch_u0), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
            return [(t, notch_u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        u_front, u_back = notch_u0, u0
    else:
        if v_cut >= v_end - 1e-6:
            placed, sq = stack(types, depth, col_width=(u1 - u0), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
            return [(t, u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        if v_cut <= v_start + 1e-6 or len(types) == 1:
            placed, sq = stack(types, depth, col_width=(u1 - notch_u0), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
            return [(t, notch_u0, u1, a + v_start, b + v_start) for t, a, b in placed], sq
        u_front, u_back = u0, notch_u0

    d_front = v_cut - v_start
    d_back = v_end - v_cut
    base_types = ["balcony" if t in ("balcony_front", "balcony_back") else t for t in types]

    def md_for(t, w_):
        return _garage_target_depth(cars, gar_w_hint or w_) if t == "garage" else ROOMS[t][2]

    best_k, best_key = 1, None
    for k in range(1, len(types)):
        min_f = sum(md_for(t, u1 - u_front) for t in base_types[:k])
        min_b = sum(md_for(t, u1 - u_back) for t in base_types[k:])
        sq_pen = max(0.0, min_f - d_front) + max(0.0, min_b - d_back)
        imbalance = abs((d_front / max(min_f, 0.1)) - (d_back / max(min_b, 0.1)))
        key = (sq_pen > 1e-6, round(sq_pen, 4), round(imbalance, 4))
        if best_key is None or key < best_key:
            best_key = key
            best_k = k

    p_front, sq_f = stack(types[:best_k], d_front, col_width=(u1 - u_front), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
    p_back, sq_b = stack(types[best_k:], d_back, col_width=(u1 - u_back), ref_bed_area=ref_bed_area, standalone_hall=standalone_hall, cars=cars, gar_w_hint=gar_w_hint)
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
    if not indoor:
        return rooms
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
    if not indoor:
        return rooms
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
        has_floor_beds = any(b["floor"] == bath["floor"] for b in beds)
        is_left = bath.get("ext_left", abs(bath["u0"] - left) < 1e-6)
        is_right = bath.get("ext_right", abs(bath["u1"] - right) < 1e-6)
        rest = dict(bath, type="dressing" if has_floor_beds else "store")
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
        bath["via"] = rest["type"]
        extra.append(rest)
    return rooms + extra


def _ref_bedroom_area_local(rooms):
    beds = [r for r in rooms if r["type"] in ("bedroom", "master_bedroom")]
    if not beds:
        return DEFAULT_REF_BEDROOM_AREA_M2
    return max(6.0, sum((r["u1"] - r["u0"]) * (r["v1"] - r["v0"]) for r in beds) / len(beds))


def _is_standalone_hall_floor(rooms, floor_num):
    """True when a floor has living_room(s) as its only main habitable room (e.g. ground-floor shop/hall)."""
    f_rooms = [r for r in rooms if r["floor"] == floor_num]
    has_living = any(r["type"] == "living_room" for r in f_rooms)
    other_habitable = any(
        r["type"] in ("bedroom", "master_bedroom", "kitchen", "dining", "study")
        for r in f_rooms
    )
    return has_living and not other_habitable


def _room_local_rects(r):
    """Return list of (u0, u1, v0, v1) sub-rectangles for a room (1 for rectangle, 2+ for L-shape)."""
    lr = r.get("local_rects")
    if lr:
        return lr
    return [(r["u0"], r["u1"], r["v0"], r["v1"])]


def orthogonal_union_polygon(rects_xy):
    """Compute exact counter-clockwise outer polygon [[x, y], ...] and area for a union of
    touching axis-aligned rectangles [(x0, y0, x1, y1), ...]. Works for rectangles, L-shapes, T-shapes."""
    if not rects_xy:
        return [], 0.0
    if len(rects_xy) == 1:
        x0, y0, x1, y1 = rects_xy[0]
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], (x1 - x0) * (y1 - y0)

    def uniq(vals, tol=1e-4):
        out = []
        for v in sorted(vals):
            if not out or v - out[-1] > tol:
                out.append(v)
        return out

    xs = uniq([c for r in rects_xy for c in (r[0], r[2])])
    ys = uniq([c for r in rects_xy for c in (r[1], r[3])])
    nx, ny = len(xs) - 1, len(ys) - 1
    if nx <= 0 or ny <= 0:
        return [], 0.0

    grid = [[False] * ny for _ in range(nx)]
    area = 0.0
    for ix in range(nx):
        mx = (xs[ix] + xs[ix + 1]) / 2.0
        for iy in range(ny):
            my = (ys[iy] + ys[iy + 1]) / 2.0
            if any(r[0] - 1e-6 <= mx <= r[2] + 1e-6 and r[1] - 1e-6 <= my <= r[3] + 1e-6 for r in rects_xy):
                grid[ix][iy] = True
                area += (xs[ix + 1] - xs[ix]) * (ys[iy + 1] - ys[iy])

    edges = {}
    for ix in range(nx):
        for iy in range(ny):
            if not grid[ix][iy]:
                continue
            if iy == 0 or not grid[ix][iy - 1]:
                edges.setdefault((ix, iy), []).append((ix + 1, iy))
            if ix == nx - 1 or not grid[ix + 1][iy]:
                edges.setdefault((ix + 1, iy), []).append((ix + 1, iy + 1))
            if iy == ny - 1 or not grid[ix][iy + 1]:
                edges.setdefault((ix + 1, iy + 1), []).append((ix, iy + 1))
            if ix == 0 or not grid[ix - 1][iy]:
                edges.setdefault((ix, iy + 1), []).append((ix, iy))

    if not edges:
        return [], area

    start_node = min(edges.keys(), key=lambda pt_: (pt_[1], pt_[0]))
    loop = [start_node]
    cur = start_node
    prev_dir = None
    for _ in range(len(edges) * 4 + 8):
        nbrs = edges.get(cur)
        if not nbrs:
            break
        if len(nbrs) == 1 or prev_dir is None:
            nxt = nbrs.pop(0)
        else:
            dx0, dy0 = prev_dir
            def turn_key(cand):
                dx1, dy1 = cand[0] - cur[0], cand[1] - cur[1]
                cross = dx0 * dy1 - dy0 * dx1
                return (-cross, abs(dx1) + abs(dy1))
            nbrs.sort(key=turn_key)
            nxt = nbrs.pop(0)
        prev_dir = (nxt[0] - cur[0], nxt[1] - cur[1])
        cur = nxt
        if cur == start_node:
            break
        loop.append(cur)

    pts = [[xs[ix], ys[iy]] for ix, iy in loop]
    cleaned = []
    m_pts = len(pts)
    for i in range(m_pts):
        p_prev = pts[(i - 1) % m_pts]
        p_curr = pts[i]
        p_next = pts[(i + 1) % m_pts]
        same_x = abs(p_prev[0] - p_curr[0]) < 1e-4 and abs(p_curr[0] - p_next[0]) < 1e-4
        same_y = abs(p_prev[1] - p_curr[1]) < 1e-4 and abs(p_curr[1] - p_next[1]) < 1e-4
        if not (same_x or same_y):
            cleaned.append(p_curr)
    return cleaned, area


def enforce_room_ratios(rooms):
    """Rebalance vertically adjacent rooms in the same column span so room areas respect
    ROOM_BED_RATIO and bedrooms become as square as possible."""
    def min_depth_of(r):
        t = r["type"]
        if t == "bathroom":
            return BATH_MIN_WIDTH_M
        if t == "garage":
            return max(2.2, r["v1"] - r["v0"])
        return max(1.0, ROOMS.get(t, ("", "", 1.5))[2])

    for _ in range(4):
        ref_bed = _ref_bedroom_area_local(rooms)
        moved = False
        for fl in sorted({r["floor"] for r in rooms}):
            standalone_hall = _is_standalone_hall_floor(rooms, fl)
            groups = {}
            for r in rooms:
                if r["floor"] != fl or r.get("col") is None:
                    continue
                if r["type"] in ("staircase", "corridor", "garage") or r.get("ensuite") or r.get("suite_door_walls"):
                    continue
                key = (r["col"], round(r["u0"], 2), round(r["u1"], 2))
                groups.setdefault(key, []).append(r)

            for grp in groups.values():
                if len(grp) < 2:
                    continue
                grp.sort(key=lambda r: r["v0"])
                for i in range(len(grp) - 1):
                    a, b = grp[i], grp[i + 1]
                    if abs(a["v1"] - b["v0"]) > 1e-4:
                        continue
                    if any(abs(other["v0"] - a["v1"]) < 1e-4 and other["floor"] == fl
                           and other not in (a, b) and other["u0"] < a["u1"] - 1e-4 and other["u1"] > a["u0"] + 1e-4
                           for other in rooms):
                        continue
                    w = a["u1"] - a["u0"]
                    if w <= 0.5:
                        continue
                    lo_a, hi_a = ROOM_BED_RATIO.get(a["type"], (0.0, 10.0))
                    lo_b, hi_b = ROOM_BED_RATIO.get(b["type"], (0.0, 10.0))
                    if standalone_hall and a["type"] == "living_room":
                        hi_a = 20.0
                    if standalone_hall and b["type"] == "living_room":
                        hi_b = 20.0

                    min_da, min_db = min_depth_of(a), min_depth_of(b)
                    max_da = max(min_da, hi_a * ref_bed / w)
                    max_db = max(min_db, hi_b * ref_bed / w)
                    soft_da = max(min_da, lo_a * ref_bed / w)
                    soft_db = max(min_db, lo_b * ref_bed / w)

                    da, db = a["v1"] - a["v0"], b["v1"] - b["v0"]
                    shift = 0.0
                    if da > max_da + 1e-4 and db < max_db - 1e-4:
                        shift = -min(da - max_da, max_db - db)
                    elif db > max_db + 1e-4 and da < max_da - 1e-4:
                        shift = min(db - max_db, max_da - da)
                    elif da < soft_da - 1e-4 and db > soft_db + 0.15:
                        shift = min(soft_da - da, db - soft_db, max_da - da)
                    elif db < soft_db - 1e-4 and da > soft_da + 0.15:
                        shift = -min(soft_db - db, da - soft_da, max_db - db)
                    else:
                        a_bed = a["type"] in ("bedroom", "master_bedroom")
                        b_bed = b["type"] in ("bedroom", "master_bedroom")
                        if a_bed or b_bed:
                            lo_shift = max(min_da - da, db - max_db, soft_da - da if da >= soft_da - 1e-4 else -1e9)
                            hi_shift = min(max_da - da, db - min_db, db - soft_db if db >= soft_db - 1e-4 else 1e9)
                            if lo_shift <= hi_shift - 0.02:
                                if a_bed and b_bed:
                                    ideal_s = ((w - da) - (w - db)) / 2.0
                                elif a_bed:
                                    ideal_s = w - da
                                else:
                                    ideal_s = db - w
                                cand_s = max(lo_shift, min(hi_shift, ideal_s))
                                if abs(cand_s) > 0.03:
                                    shift = cand_s

                    if abs(shift) > 0.02:
                        new_v = a["v1"] + shift
                        if new_v - a["v0"] >= min_da - 1e-4 and b["v1"] - new_v >= min_db - 1e-4:
                            a["v1"] = new_v
                            b["v0"] = new_v
                            moved = True
        if not moved:
            break
    return rooms


def reclaim_unused_spaces(rooms, U, V, extra_spares=()):
    """Reclaim unused space inside oversized inner staircase bays and beside compact car
    parking bays by merging into adjacent habitable rooms (preferring clean rectangular
    merges first, otherwise creating seamless L-shaped non-rectangular rooms)."""
    spares_by_floor = {}
    for fl, rect in extra_spares:
        spares_by_floor.setdefault(fl, []).append(rect)

    for r in rooms:
        if r["type"] != "staircase" or r.get("is_exterior"):
            continue
        rw = r["u1"] - r["u0"]
        fw = r.get("footprint_w_m", rw)
        req_w = max(0.95, min(rw, fw))
        if rw - req_w < 0.45:
            continue
        fl = r["floor"]
        fl_corrs = [c for c in rooms if c["floor"] == fl and c["type"] == "corridor"]
        hug_right = any(abs(c["u0"] - r["u1"]) < 1e-4 and min(c["v1"], r["v1"]) - max(c["v0"], r["v0"]) > 0.5 for c in fl_corrs)
        hug_left = any(abs(c["u1"] - r["u0"]) < 1e-4 and min(c["v1"], r["v1"]) - max(c["v0"], r["v0"]) > 0.5 for c in fl_corrs)

        old_u0, old_u1 = r["u0"], r["u1"]
        if hug_right and not hug_left:
            r["u0"] = old_u1 - req_w
            r["ext_left"] = (r["u0"] < 1e-6)
            r["corridor_side"] = "right"
            spare = (old_u0, r["u0"], r["v0"], r["v1"])
        elif hug_left and not hug_right:
            r["u1"] = old_u0 + req_w
            r["ext_right"] = (abs(r["u1"] - U) < 1e-6)
            r["corridor_side"] = "left"
            spare = (r["u1"], old_u1, r["v0"], r["v1"])
        elif old_u0 < 1e-6:
            r["u1"] = old_u0 + req_w
            r["ext_right"] = (abs(r["u1"] - U) < 1e-6)
            spare = (r["u1"], old_u1, r["v0"], r["v1"])
        else:
            r["u0"] = old_u1 - req_w
            r["ext_left"] = (r["u0"] < 1e-6)
            spare = (old_u0, r["u0"], r["v0"], r["v1"])
        spares_by_floor.setdefault(fl, []).append(spare)

    absorb_rank = {
        "living_room": 0, "bedroom": 1, "master_bedroom": 1, "dining": 2,
        "study": 2, "kitchen": 3, "store": 4, "dressing": 5, "garden": 6, "bathroom": 8,
    }

    def merge_spare_into_room(r, sp):
        su0, su1, sv0, sv1 = sp
        rects = list(_room_local_rects(r))
        merged_flush = False
        for idx, (ru0, ru1, rv0, rv1) in enumerate(rects):
            if abs(ru0 - su0) < 1e-4 and abs(ru1 - su1) < 1e-4 and (abs(rv1 - sv0) < 1e-4 or abs(sv1 - rv0) < 1e-4):
                rects[idx] = (ru0, ru1, min(rv0, sv0), max(rv1, sv1))
                merged_flush = True
                break
            if abs(rv0 - sv0) < 1e-4 and abs(rv1 - sv1) < 1e-4 and (abs(ru1 - su0) < 1e-4 or abs(su1 - ru0) < 1e-4):
                rects[idx] = (min(ru0, su0), max(ru1, su1), rv0, rv1)
                merged_flush = True
                break
        if merged_flush:
            if len(rects) == 1:
                r["u0"], r["u1"], r["v0"], r["v1"] = rects[0]
                r.pop("local_rects", None)
            else:
                r["local_rects"] = rects
        else:
            rects.append(sp)
            rects.sort(key=lambda rc: -((rc[1] - rc[0]) * (rc[3] - rc[2])))
            r["u0"], r["u1"], r["v0"], r["v1"] = rects[0]
            r["local_rects"] = rects
        if su0 < 1e-6:
            r["ext_left"] = True
        if abs(su1 - U) < 1e-6:
            r["ext_right"] = True
        if sv0 < 1e-6:
            r["ext_front"] = True
        if abs(sv1 - V) < 1e-6:
            r["ext_back"] = True

    ref_bed = _ref_bedroom_area_local(rooms)

    for fl, spares in spares_by_floor.items():
        fl_rooms = [r for r in rooms if r["floor"] == fl and r["type"] in absorb_rank]
        for sp in spares:
            su0, su1, sv0, sv1 = sp
            if su1 - su0 < 0.35 or sv1 - sv0 < 0.35:
                continue
            sp_area = (su1 - su0) * (sv1 - sv0)
            cands = []
            for r in fl_rooms:
                if r.get("ensuite"):
                    continue
                for ru0, ru1, rv0, rv1 in _room_local_rects(r):
                    ov_u = min(ru1, su1) - max(ru0, su0)
                    ov_v = min(rv1, sv1) - max(rv0, sv0)
                    touch_h = (abs(rv1 - sv0) < 1e-4 or abs(sv1 - rv0) < 1e-4) and ov_u >= 0.7
                    touch_v = (abs(ru1 - su0) < 1e-4 or abs(su1 - ru0) < 1e-4) and ov_v >= 0.7
                    if not (touch_h or touch_v):
                        continue
                    is_flush = (
                        (touch_h and abs(ru0 - su0) < 1e-4 and abs(ru1 - su1) < 1e-4)
                        or (touch_v and abs(rv0 - sv0) < 1e-4 and abs(rv1 - sv1) < 1e-4)
                    )
                    cur_area = sum((a1 - a0) * (b1 - b0) for a0, a1, b0, b1 in _room_local_rects(r))
                    hi_r = ROOM_BED_RATIO.get(r["type"], (0.0, 10.0))[1]
                    if r["type"] == "living_room" and _is_standalone_hall_floor(rooms, fl):
                        hi_r = 20.0
                    over_cap = max(0.0, (cur_area + sp_area) / max(ref_bed, 1.0) - hi_r)
                    cands.append((
                        1 if r["type"] == "bathroom" else 0,
                        over_cap > 0.15,
                        round(over_cap, 2),
                        0 if is_flush else 1,
                        absorb_rank[r["type"]],
                        -max(ov_u if touch_h else 0.0, ov_v if touch_v else 0.0),
                        r,
                    ))
            if cands:
                cands.sort(key=lambda x: x[:-1])
                best_r = cands[0][-1]
                if best_r["type"] == "bathroom" and sp_area >= 2.2:
                    rooms.append({
                        "type": "store", "floor": fl, "u0": su0, "u1": su1, "v0": sv0, "v1": sv1,
                        "col": best_r.get("col"),
                        "ext_left": (su0 < 1e-6), "ext_right": (abs(su1 - U) < 1e-6),
                        "ext_front": (sv0 < 1e-6), "ext_back": (abs(sv1 - V) < 1e-6),
                        "open": best_r.get("open", False),
                        "corridor_side": best_r.get("corridor_side"),
                        "reclaimed_store": True,
                    })
                else:
                    merge_spare_into_room(best_r, sp)
            elif sp_area >= 1.5:
                any_adj = []
                for r in rooms:
                    if r["floor"] != fl or r["type"] in ("staircase", "corridor", "garage", "balcony"):
                        continue
                    for ru0, ru1, rv0, rv1 in _room_local_rects(r):
                        ov_u = min(ru1, su1) - max(ru0, su0)
                        ov_v = min(rv1, sv1) - max(rv0, sv0)
                        if ((abs(rv1 - sv0) < 1e-4 or abs(sv1 - rv0) < 1e-4) and ov_u >= 0.5) or                            ((abs(ru1 - su0) < 1e-4 or abs(su1 - ru0) < 1e-4) and ov_v >= 0.5):
                            any_adj.append(r)
                            break
                if any_adj:
                    merge_spare_into_room(any_adj[0], sp)
    return rooms

def _cross_corridor_width(U, floor_corr, col_w):
    """Choose passage width (m) for a horizontal cross-corridor so it is never squarish."""
    w = min(1.1, max(0.9, floor_corr * 0.92))
    if col_w > 0.1 and col_w / w < 1.55:
        w = max(CORRIDOR_MIN_WIDTH_M, col_w / 1.65)
    return min(CORRIDOR_MAX_WIDTH_M, max(CORRIDOR_MIN_WIDTH_M, round(w, 3)))


def layout_local(inp, U, V, mirror, flip_public, flip_private, plan="central", ratio=0.5, zoned=False,
                 all_attached=False, bath_last=False, branch_side=1):
    """Rooms in local coords inside the buffered box [0, U] x [0, V].
    Supports per-floor corridor counts (0, 1, 2, 3), passage-proportioned corridors,
    exterior stair notches, compact car parking (~6 m^2/car), and reclaimed spaces."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    rise_m = inp["wall_height"] * k
    stair_w = inp["stair_width"] * k
    ref_bed_est = estimate_ref_bedroom_area(inp, U, V)
    cars_f1 = inp["floor_configs"][0]["parking_spaces"]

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
    extra_spares = []
    for fi, types in enumerate(floors):
        types = list(types)
        in_role = role_for(fi, is_inside=True)
        ext_role = role_for(fi, is_inside=False)
        has_ext = bool(ext_plan and ext_role)
        ext_mode = ext_plan["mode"] if has_ext else None
        sw = ext_plan["sw"] if has_ext else 0.0
        want_garden = (fi == 0 and inp.get("has_garden", False))
        floor_cars = cars_f1 if fi == 0 else 0
        standalone_hall = (
            ("living_room" in types)
            and not any(t in ("bedroom", "master_bedroom", "suite_bed", "suite_master", "kitchen", "dining", "study") for t in types)
        )

        n_corrs = int(inp["floor_configs"][fi].get("corridors", 1))
        floor_is_open = (n_corrs == 0)
        floor_corr = min(1.2, max(0.9, U * 0.12), U * 0.28)
        if floor_is_open or plan.startswith("open"):
            floor_is_open = True
            floor_corr = 0.0
            left = U * ratio if U >= 4.2 else U
            spans = [(0.0, left), (left, U)] if U >= 4.2 else [(0.0, U)]
            hall = (left, left)
        elif plan != "side" and (U - floor_corr) * min(ratio, 1 - ratio) >= 2.0:
            left = (U - floor_corr) * ratio
            spans, hall = [(0.0, left), (left + floor_corr, U)], (left, left + floor_corr)
        else:
            spans, hall = [(0.0, U - floor_corr)], (U - floor_corr, U)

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
        garden_placed = False
        has_hall_front = (plan.endswith("hall") and fi == 0 and "living_room" in types
                          and any(t not in ("living_room", "garage") for t in types))

        if has_hall_front:
            has_gar = ("garage" in types) and floor_cars > 0
            target_gar_area = CAR_AREA_M2 * floor_cars
            if has_gar:
                start = max(3.0, min(4.5, math.sqrt(target_gar_area * 1.15)))
            else:
                start = min(4.5, max(3.0, f_v1 * 0.25))
            types.remove("living_room")
            types = [t for t in types if t != "garage"]
            if has_ext and ext_mode != "l_shape" and ext_fd < start and start - ext_fd <= 1.5:
                ext_fd = start
            front_u0 = sw if (has_ext and ext_mode != "l_shape") else 0.0
            front_U = U - front_u0
            liv_u0 = front_u0
            if has_gar:
                bay_w = max(2.0, min(front_U - 2.6, target_gar_area / max(start, 2.0)))
                floor_items.append({"type": "garage", "floor": 1, "cars": floor_cars,
                                    "u0": front_u0, "u1": front_u0 + bay_w,
                                    "v0": 0.0, "v1": start, "col": None,
                                    "ext_left": True, "ext_right": False,
                                    "ext_front": True, "ext_back": False})
                liv_u0 = front_u0 + bay_w
            if want_garden and (U - liv_u0) >= 4.2:
                g_w = min(2.8, max(1.6, (U - liv_u0) * 0.32))
                g_u1 = liv_u0 + g_w
                floor_items.append({"type": "garden", "floor": 1,
                                    "u0": liv_u0, "u1": g_u1,
                                    "v0": 0.0, "v1": start, "col": None,
                                    "corridor_side": "right", "via": "living_room",
                                    "ext_left": (not has_gar), "ext_right": False,
                                    "ext_front": True, "ext_back": False})
                liv_u0 = g_u1
                garden_placed = True
            liv_item = {"type": "living_room", "floor": 1,
                        "u0": liv_u0, "u1": U,
                        "v0": 0.0, "v1": start, "col": None,
                        "ext_left": (not has_gar and not garden_placed), "ext_right": True,
                        "ext_front": True, "ext_back": False}
            if floor_corr > 0:
                liv_item["hall"] = hall
            else:
                liv_item["open"] = True
            floor_items.append(liv_item)

        porch_garden_col = None
        if want_garden and not garden_placed:
            if "garage" not in types:
                types.append("garden")
                garden_placed = True

        cols = split_columns(types, stair_d, n_cols)
        day = [t for t in types if ROOMS[t][4] <= 4]
        night = [t for t in types if ROOMS[t][4] > 4]
        if zoned and n_cols == 2 and day and night:
            cols = [night, day]

        merged_open = False
        if n_cols == 2 and (not cols[0] or not cols[1]):
            merged_types = cols[0] + cols[1]
            if n_corrs >= 1:
                if len(merged_types) >= 2:
                    cols = [[merged_types[0]], merged_types[1:]]
                else:
                    cols = [merged_types]
                    spans = [(0.0, U - floor_corr)]
                    hall = (U - floor_corr, U)
                    if in_role:
                        in_spec = stair_geometry(rise_m, stair_w, f_v1 * 0.45, U - floor_corr,
                                                 prefer=inp["stair_shape"], is_exterior=False)
                        stair_d = min(in_spec["footprint_d_m"], f_v1 * 0.45)
            else:
                rem_depth = f_v1 - start - stair_d
                if not in_role or rem_depth >= sum(ROOMS[t][2] for t in merged_types) - 1e-6:
                    cols = [merged_types]
                    spans = [(0.0, U)]
                    floor_corr = 0.0
                    if in_role:
                        in_spec = stair_geometry(rise_m, stair_w, f_v1 * 0.45, U,
                                                 prefer=inp["stair_shape"], is_exterior=False)
                    merged_open = True

        if want_garden and not garden_placed:
            gar_ci = next((ci for ci, col in enumerate(cols) if "garage" in col), None)
            if gar_ci is not None:
                eff_w = (spans[gar_ci][1] - (sw if (gar_ci == 0 and has_ext and ext_mode != "l_shape") else spans[gar_ci][0]))
                min_gar_w = (CAR_AREA_M2 * floor_cars) / 4.2
                if eff_w >= max(3.8, min_gar_w + 1.5) and start < 1e-6:
                    porch_garden_col = gar_ci
                    garden_placed = True
                else:
                    cols[gar_ci].append("garden")
                    garden_placed = True
            else:
                cols[0].append("garden")
                garden_placed = True

        leg1_v0 = max(start, V - sw - ext_plan["run1"]) if (has_ext and ext_mode == "l_shape") else V
        leg2_u1 = (sw + ext_plan["run2"]) if (has_ext and ext_mode == "l_shape") else 0.0

        # Pin all balconies on this floor to true vertices (corners) of the house [0, U] x [0, V]
        bal_overrides = []
        corr_v0 = start
        corr_top = (V - sw) if (has_ext and ext_mode == "l_shape" and floor_corr and hall[0] < leg2_u1 - 1e-6) else V
        stair_bal_u1 = None

        total_bals = sum(col.count("balcony") for col in cols)
        if total_bals > 0:
            orig_bal_cols = []
            for ci, col in enumerate(cols):
                while "balcony" in col:
                    col.remove("balcony")
                    orig_bal_cols.append(ci)

            def vertex_slot_ok(ci, end, col_len_after, has_front_blocker):
                u0_, u1_ = spans[ci]
                c_top = (V - sw) if (has_ext and ext_mode == "l_shape" and u0_ < leg2_u1 - 1e-6) else V
                v_e = c_top - (stair_d if ci == 0 else 0.0)
                if v_e <= start + 1e-6:
                    return False
                uses_n = (ci == 0 and has_ext and u1_ - sw >= 1.8)
                if end == "front":
                    if start > 1e-6 or has_front_blocker:
                        return False
                    if ci == 0 and has_ext:
                        if ext_mode != "l_shape":
                            ru0_ = sw
                        elif uses_n and (leg1_v0 >= v_e - 1e-6 or (leg1_v0 > start + 1e-6 and col_len_after >= 2)):
                            ru0_ = u0_
                        else:
                            ru0_ = sw
                    else:
                        ru0_ = u0_
                    return (ru0_ < 1e-6 or abs(u1_ - U) < 1e-6)
                else:
                    if abs(v_e - V) > 1e-6:
                        return False
                    if ci == 0 and has_ext:
                        if ext_mode == "l_shape":
                            return False
                        if uses_n and (ext_fd <= start + 1e-6 or (ext_fd < v_e - 1e-6 and col_len_after >= 2)):
                            ru0_ = u0_
                        else:
                            ru0_ = sw
                    else:
                        ru0_ = u0_
                    return (ru0_ < 1e-6 or abs(u1_ - U) < 1e-6)

            used_slots = set()
            used_override_kinds = set()
            for bi in range(total_bals):
                pref_ci = orig_bal_cols[bi] if bi < len(orig_bal_cols) else 0
                slot_cands = []
                for ci in range(len(cols)):
                    has_blocker = ("garage" in cols[ci] or "garden" in cols[ci] or porch_garden_col == ci)
                    for end in ("front", "back"):
                        if (ci, end) in used_slots:
                            continue
                        col_len_after = len(cols[ci]) + 1
                        if vertex_slot_ok(ci, end, col_len_after, has_blocker):
                            col_depth_need = sum(
                                ROOMS["balcony" if t.startswith("balcony_") else t][2] for t in cols[ci]
                            ) + (stair_d if ci == 0 else 0.0)
                            slot_cands.append((0 if end == "front" else 1, 0 if ci == pref_ci else 1, col_depth_need, ci, end))
                if slot_cands:
                    slot_cands.sort()
                    _, _, _, chosen_ci, chosen_end = slot_cands[0]
                    used_slots.add((chosen_ci, chosen_end))
                    cols[chosen_ci].append(f"balcony_{chosen_end}")
                else:
                    placed_fb = False
                    if not placed_fb and "corr_back" not in used_override_kinds and floor_corr and abs(hall[1] - U) < 1e-6:
                        if abs(corr_top - V) < 1e-6 and V - corr_v0 >= 2.6:
                            max_bd = (stair_d - 1.25) if in_role else (V - corr_v0 - 1.5)
                            bal_d = min(2.2, max(1.2, max_bd))
                            if V - bal_d >= corr_v0 + 1.25:
                                corr_top = V - bal_d
                                bal_overrides.append(("corr_back", hall[0], U, corr_top, V))
                                used_override_kinds.add("corr_back")
                                placed_fb = True
                    if not placed_fb and "corr_front" not in used_override_kinds and floor_corr and abs(hall[1] - U) < 1e-6:
                        if fi > 0 and corr_v0 < 1e-6 and corr_top >= 2.6:
                            bal_d = min(2.0, max(1.2, corr_top * 0.16))
                            corr_v0 = bal_d
                            bal_overrides.append(("corr_front", hall[0], U, 0.0, bal_d))
                            used_override_kinds.add("corr_front")
                            placed_fb = True
                    if not placed_fb and "rear_right_notch" not in used_override_kinds and has_ext and ext_mode == "l_shape" and U - leg2_u1 >= 1.0:
                        bal_u0 = max(leg2_u1, spans[-1][0]) if U - max(leg2_u1, spans[-1][0]) >= 1.0 else leg2_u1
                        bal_overrides.append(("rear_right_notch", bal_u0, U, V - sw, V))
                        used_override_kinds.add("rear_right_notch")
                        placed_fb = True
                    if not placed_fb and "stair_corner" not in used_override_kinds and len(cols) == 1 and in_role and abs(spans[0][1] - U) < 1e-6:
                        c_top0 = (V - sw) if (has_ext and ext_mode == "l_shape" and spans[0][0] < leg2_u1 - 1e-6) else V
                        in_u0_est = sw if (has_ext and ext_mode != "l_shape" and ext_fd > c_top0 - stair_d + 1e-6) else spans[0][0]
                        if abs(c_top0 - V) < 1e-6 and U - in_u0_est >= 2.1:
                            bal_w = min(max(1.2, U * 0.35), U - in_u0_est - 0.95)
                            if bal_w >= 1.0:
                                stair_bal_u1 = U - bal_w
                                bal_overrides.append(("stair_corner", stair_bal_u1, U, c_top0 - stair_d, V))
                                used_override_kinds.add("stair_corner")
                                placed_fb = True
                    if not placed_fb and "front_hall_corner" not in used_override_kinds and has_hall_front:
                        liv = next((x for x in floor_items if x["type"] == "living_room"), None)
                        if liv and liv["u1"] - liv["u0"] >= 3.2:
                            bal_w = min(2.2, max(1.2, (liv["u1"] - liv["u0"]) * 0.3))
                            bal_u0 = liv["u1"] - bal_w
                            liv["u1"] = bal_u0
                            liv["ext_right"] = False
                            bal_overrides.append(("front_hall_corner", bal_u0, U, 0.0, liv["v1"]))
                            used_override_kinds.add("front_hall_corner")
                            placed_fb = True
                    if not placed_fb and "front_garage_corner" not in used_override_kinds and len(cols) == 1 and start < 1e-6 and "garage" in cols[0]:
                        gar_bal_w = min(1.5, max(1.0, U - 2.2))
                        if abs(spans[0][1] - U) < 1e-6 and U - gar_bal_w >= 2.0:
                            bal_overrides.append(("front_garage_corner", U - gar_bal_w, U, 0.0, None))
                            used_override_kinds.add("front_garage_corner")
                            placed_fb = True
                    if not placed_fb:
                        target_ci = min(range(len(cols)), key=lambda ci: len(cols[ci]))
                        cols[target_ci].append("balcony_back")

            if len(cols) == 2:
                for empty_ci in (0, 1):
                    other_ci = 1 - empty_ci
                    if not cols[empty_ci] and len(cols[other_ci]) >= 2:
                        movable = [t for t in cols[other_ci] if t not in ("garage", "garden", "balcony_front", "balcony_back")]
                        if movable:
                            mv = min(movable, key=lambda t: ROOMS[t][2])
                            cols[other_ci].remove(mv)
                            cols[empty_ci].append(mv)

        has_corr_back = any(bo[0] == "corr_back" for bo in bal_overrides)
        has_corr_front = any(bo[0] == "corr_front" for bo in bal_overrides)

        extra_corrs_needed = max(0, n_corrs - 1) if floor_corr > 0 else 0
        col_branch_counts = [0] * len(cols)
        if extra_corrs_needed > 0:
            if len(cols) == 1:
                col_branch_counts[0] = extra_corrs_needed
            else:
                def col_cap(ci_):
                    u0_, u1_ = spans[ci_]
                    eff_w_ = (u1_ - sw) if (ci_ == 0 and has_ext) else (u1_ - u0_)
                    c_top_ = (V - sw) if (has_ext and ext_mode == "l_shape" and u0_ < leg2_u1 - 1e-6) else V
                    avail_d_ = c_top_ - (stair_d if ci_ == 0 else 0.0) - start
                    return (eff_w_ >= 1.45 and avail_d_ >= 2.2), eff_w_, avail_d_

                pref_order = [branch_side % 2, 1 - (branch_side % 2)]
                for _ in range(extra_corrs_needed):
                    pick = min(
                        pref_order,
                        key=lambda ci_: (
                            0 if col_cap(ci_)[0] else 1,
                            col_branch_counts[ci_],
                            0 if (ci_ == 1 or not has_ext) else 1,
                            -round(col_cap(ci_)[2], 2),
                            pref_order.index(ci_),
                        ),
                    )
                    col_branch_counts[pick] += 1

        cross_corridors = []
        for ci, col in enumerate(cols):
            def order(t):
                if t == "balcony_front":
                    return -10
                if t == "balcony_back":
                    return 99
                k_ord = ROOMS[t][4]
                if (flip_public and t in PUBLIC) or (flip_private and k_ord >= 5):
                    k_ord = {True: 4, False: 16}[t in PUBLIC] - k_ord
                return 20 if bath_last and t == "bathroom" else k_ord
            col.sort(key=order)
            u0, u1 = spans[ci]
            col_top = (V - sw) if (has_ext and ext_mode == "l_shape" and u0 < leg2_u1 - 1e-6) else V
            v_end = col_top - (stair_d if ci == 0 else 0.0)

            gar_w_hint = None
            if ci == porch_garden_col:
                eff_span_w = (u1 - (sw if (ci == 0 and has_ext and ext_mode != "l_shape") else u0))
                gar_w_hint = max(2.0, eff_span_w - 1.65)

            n_br = col_branch_counts[ci]
            if n_br > 0 and v_end - start >= 1.8:
                eff_u0_min = sw if (ci == 0 and has_ext) else u0
                cw = _cross_corridor_width(U, floor_corr, u1 - eff_u0_min)
                max_cw_total = max(0.85 * n_br, (v_end - start) * 0.32)
                if cw * n_br > max_cw_total:
                    cw = max(CORRIDOR_MIN_WIDTH_M, round(max_cw_total / n_br, 3))

                groups = []
                if n_br == 1:
                    if len(col) >= 2:
                        split_k = max(1, min(len(col) - 1, len(col) // 2))
                        groups = [col[:split_k], col[split_k:]]
                    elif len(col) == 1:
                        groups = [col[:1], []] if col[0] in ("balcony_front", "garage") else [[], col[:1]]
                    else:
                        groups = [[], []]
                else:
                    if len(col) >= 3:
                        k1 = max(1, len(col) // 3)
                        k2 = max(k1 + 1, (2 * len(col)) // 3)
                        groups = [col[:k1], col[k1:k2], col[k2:]]
                    elif len(col) == 2:
                        if col[0] in ("balcony_front", "garage"):
                            groups = [[col[0]], [col[1]], []]
                        elif col[-1] == "balcony_back":
                            groups = [[], [col[0]], [col[1]]]
                        else:
                            groups = [[col[0]], [], [col[1]]]
                    elif len(col) == 1:
                        groups = [[col[0]], [], []] if col[0] in ("balcony_front", "garage") else [[], [], [col[0]]]
                    else:
                        groups = [[], [], []]

                avail_room_d = max(0.5, (v_end - start) - n_br * cw)
                non_empty = [gi for gi, g in enumerate(groups) if g]
                grp_mins = []
                for g in groups:
                    gm = sum(
                        _garage_target_depth(floor_cars, gar_w_hint or (u1 - u0))
                        if t == "garage" else ROOMS["balcony" if t.startswith("balcony_") else t][2]
                        for t in g
                    )
                    grp_mins.append(gm)
                tot_gm = sum(grp_mins)
                grp_depths = [0.0] * len(groups)
                if tot_gm > 1e-6:
                    for gi in non_empty:
                        grp_depths[gi] = avail_room_d * (grp_mins[gi] / tot_gm)

                placed_u, squeezed = [], False
                cur_v = start
                for gi, g in enumerate(groups):
                    gd = grp_depths[gi]
                    if g and gd > 1e-6:
                        gv0, gv1 = cur_v, cur_v + gd
                        if ci == 0 and has_ext and u1 - sw >= 1.8:
                            if ext_mode == "l_shape":
                                pu, sq = stack_around_notch(
                                    g, gv0, gv1, u0, u1, sw, leg1_v0, notch_at="back",
                                    ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint
                                )
                            else:
                                pu, sq = stack_around_notch(
                                    g, gv0, gv1, u0, u1, sw, ext_fd, notch_at="front",
                                    ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint
                                )
                        else:
                            eff_u0_ = sw if (ci == 0 and has_ext) else u0
                            pl_, sq = stack(g, gd, col_width=(u1 - eff_u0_),
                                            ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint)
                            pu = [(t, eff_u0_, u1, a + gv0, b + gv0) for t, a, b in pl_]
                        placed_u.extend(pu)
                        squeezed |= sq
                        cur_v = gv1
                    if gi < n_br:
                        cv0, cv1 = cur_v, cur_v + cw
                        cu0 = u0
                        if ci == 0 and has_ext:
                            if ext_mode == "l_shape":
                                if cv1 > leg1_v0 + 1e-6:
                                    cu0 = sw
                            else:
                                if cv0 < ext_fd - 1e-6:
                                    cu0 = sw
                        if (u1 - cu0) / max(cw, 0.1) < CORRIDOR_MIN_ASPECT + 0.05 and (u1 - cu0) >= 1.25:
                            cw_adj = max(CORRIDOR_MIN_WIDTH_M, round((u1 - cu0) / (CORRIDOR_MIN_ASPECT + 0.15), 3))
                            if cw_adj < cw:
                                cv1 = cv0 + cw_adj
                        cross_corridors.append({
                            "type": "corridor", "floor": fi + 1,
                            "u0": cu0, "u1": u1, "v0": cv0, "v1": cv1, "col": None,
                            "is_branch": True, "branch_col": ci,
                            "ext_left": (abs(cu0) < 1e-6),
                            "ext_right": (abs(u1 - U) < 1e-6),
                            "ext_front": (abs(cv0) < 1e-6),
                            "ext_back": (abs(cv1 - V) < 1e-6),
                        })
                        cur_v = cv1
                if placed_u and v_end - cur_v > 1e-4:
                    t_, lu0_, lu1_, lv0_, lv1_ = placed_u[-1]
                    if abs(lv1_ - cur_v) < 1e-3:
                        placed_u[-1] = (t_, lu0_, lu1_, lv0_, v_end)
            elif ci == 0 and has_ext and u1 - sw >= 1.8:
                if ext_mode == "l_shape":
                    placed_u, squeezed = stack_around_notch(
                        col, start, v_end, u0, u1, sw, leg1_v0, notch_at="back",
                        ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint
                    )
                else:
                    placed_u, squeezed = stack_around_notch(
                        col, start, v_end, u0, u1, sw, ext_fd, notch_at="front",
                        ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint
                    )
            else:
                eff_u0 = sw if (ci == 0 and has_ext) else u0
                placed, squeezed = stack(col, v_end - start, col_width=(u1 - eff_u0),
                                         ref_bed_area=ref_bed_est, standalone_hall=standalone_hall, cars=floor_cars, gar_w_hint=gar_w_hint)
                placed_u = [(t, eff_u0, u1, a + start, b + start) for t, a, b in placed]

            tight |= squeezed
            porch_split_done = False
            for t, ru0, ru1, v0, v1 in placed_u:
                for bi_o, bo in enumerate(bal_overrides):
                    if bo[0] == "front_garage_corner" and t == "garage" and v0 < 1e-6 and bo[4] is None:
                        ru1 = bo[1]
                        bal_overrides[bi_o] = ("front_garage_corner", bo[1], bo[2], 0.0, v1)
                if t == "garage" and v0 < 1e-6 and floor_cars > 0:
                    span_w = ru1 - ru0
                    gar_depth = max(v1 - v0, 1.5)
                    target_gar_area = CAR_AREA_M2 * floor_cars
                    if ci == porch_garden_col and not porch_split_done and span_w >= 3.5:
                        porch_split_done = True
                        gar_w = max(2.0, min(span_w - 1.4, target_gar_area / gar_depth))
                        if ci == 0 and (len(spans) >= 2 or floor_corr):
                            g_u0, g_u1 = ru0, ru0 + gar_w
                            gd_u0, gd_u1 = g_u1, ru1
                            gd_corr = "right"
                        elif ci == 1:
                            gd_u0, gd_u1 = ru0, ru1 - gar_w
                            g_u0, g_u1 = gd_u1, ru1
                            gd_corr = "left"
                        else:
                            g_u0, g_u1 = ru0, ru0 + gar_w
                            gd_u0, gd_u1 = g_u1, ru1
                            gd_corr = "left"
                        gd_item = {
                            "type": "garden", "floor": fi + 1, "u0": gd_u0, "u1": gd_u1,
                            "v0": v0, "v1": v1, "col": None,
                            "corridor_side": gd_corr,
                            "ext_left": (gd_u0 < 1e-6),
                            "ext_right": (abs(gd_u1 - U) < 1e-6),
                            "ext_front": True,
                            "ext_back": (abs(v1 - col_top) < 1e-6),
                        }
                        if merged_open or floor_is_open or plan.startswith("open"):
                            gd_item["open"] = True
                        floor_items.append(gd_item)
                        ru0, ru1 = g_u0, g_u1
                    elif not porch_split_done and span_w * gar_depth > target_gar_area * 1.35:
                        gar_w = max(2.0, target_gar_area / gar_depth)
                        if span_w - gar_w >= 1.4 and len(placed_u) >= 2:
                            if ci == 0 and (len(spans) >= 2 or floor_corr):
                                g_u0, g_u1 = ru0, ru0 + gar_w
                                sp_u0, sp_u1 = g_u1, ru1
                            elif ci == 1:
                                sp_u0, sp_u1 = ru0, ru1 - gar_w
                                g_u0, g_u1 = sp_u1, ru1
                            else:
                                g_u0, g_u1 = ru0, ru0 + gar_w
                                sp_u0, sp_u1 = g_u1, ru1
                            extra_spares.append((fi + 1, (sp_u0, sp_u1, v0, v1)))
                            ru0, ru1 = g_u0, g_u1
                            porch_split_done = True

                d = {
                    "type": t, "floor": fi + 1, "u0": ru0, "u1": ru1,
                    "v0": v0, "v1": v1, "col": ci,
                    "ext_left": (ru0 < 1e-6) if (t == "garage" and porch_split_done) else (ci == 0),
                    "ext_right": (abs(ru1 - U) < 1e-6),
                    "ext_front": (abs(v0) < 1e-6),
                    "ext_back": (abs(v1 - col_top) < 1e-6),
                }
                if t == "garage":
                    d["cars"] = floor_cars
                if has_corr_back and v1 > corr_top + 1e-6:
                    d["door_v_max"] = corr_top
                if has_corr_front and v0 < corr_v0 - 1e-6:
                    d["door_v_min"] = corr_v0
                if merged_open or floor_is_open or plan.startswith("open"):
                    d["open"] = True
                floor_items.append(d)

            if ci == 0 and in_role:
                in_u0 = sw if (has_ext and ext_mode != "l_shape" and ext_fd > v_end + 1e-6) else u0
                if has_ext and ext_mode == "l_shape" and leg1_v0 < col_top - 1e-6:
                    in_u0 = sw
                in_u1 = stair_bal_u1 if stair_bal_u1 is not None else u1
                st = make_stair_dict(
                    fi + 1, in_u0, in_u1, v_end, col_top, ci,
                    location="inside", role=in_role, spec=in_spec,
                )
                st["ext_left"] = True
                st["ext_right"] = (abs(in_u1 - U) < 1e-6)
                st["ext_front"] = (abs(v_end) < 1e-6)
                st["ext_back"] = True
                if has_corr_back and col_top > corr_top + 1e-6:
                    st["door_v_max"] = corr_top
                if merged_open or floor_is_open or plan.startswith("open"):
                    st["open"] = True
                floor_items.append(st)

        for bkind, bu0, bu1, bv0, bv1 in bal_overrides:
            if bv1 is None:
                continue
            bal_d = {
                "type": "balcony", "floor": fi + 1,
                "u0": bu0, "u1": bu1, "v0": bv0, "v1": bv1, "col": None,
                "ext_left": (bu0 < 1e-6),
                "ext_right": (abs(bu1 - U) < 1e-6),
                "ext_front": (bv0 < 1e-6),
                "ext_back": (abs(bv1 - V) < 1e-6),
            }
            if bkind == "corr_back":
                bal_d["corridor_side"] = "front"
            elif bkind == "corr_front":
                bal_d["corridor_side"] = "back"
            elif bkind == "rear_right_notch":
                bal_d["corridor_side"] = "front"
                bal_d["via"] = "bedroom"
                if merged_open or floor_is_open or plan.startswith("open"):
                    bal_d["open"] = True
            elif bkind == "stair_corner":
                bal_d["open"] = True
            elif bkind == "front_hall_corner":
                bal_d["corridor_side"] = "left"
                bal_d["via"] = "living_room"
                if merged_open or floor_is_open or plan.startswith("open"):
                    bal_d["open"] = True
            elif bkind == "front_garage_corner":
                bal_d["corridor_side"] = "back"
                if merged_open or floor_is_open or plan.startswith("open"):
                    bal_d["open"] = True
            floor_items.append(bal_d)

        if floor_corr:
            floor_items.append({
                "type": "corridor", "floor": fi + 1,
                "u0": hall[0], "u1": hall[1], "v0": corr_v0, "v1": corr_top, "col": None,
                "is_spine": True,
                "ext_left": (abs(hall[0]) < 1e-6),
                "ext_right": (abs(hall[1] - U) < 1e-6),
                "ext_front": (abs(corr_v0) < 1e-6),
                "ext_back": (abs(corr_top - V) < 1e-6),
            })
            floor_items.extend(cross_corridors)

        if has_ext:
            spec = ext_plan["spec"]
            if ext_mode == "l_shape":
                st1 = make_stair_dict(
                    fi + 1, 0.0, sw, leg1_v0, V, None,
                    location="outside", role=ext_role, spec=spec,
                    in_setback=False, exterior_side="left", stair_leg=1,
                )
                if merged_open or floor_is_open or plan.startswith("open"):
                    st1["open"] = True
                floor_items.append(st1)
                if leg2_u1 > sw + 1e-6:
                    st2 = make_stair_dict(
                        fi + 1, sw, leg2_u1, V - sw, V, None,
                        location="outside", role=ext_role, spec=spec,
                        in_setback=False, exterior_side="left", stair_leg=2,
                    )
                    if merged_open or floor_is_open or plan.startswith("open"):
                        st2["open"] = True
                    floor_items.append(st2)
            else:
                st_out = make_stair_dict(
                    fi + 1, 0.0, sw, 0.0, ext_fd, None,
                    location="outside", role=ext_role, spec=spec,
                    in_setback=False, exterior_side="left",
                )
                if merged_open or floor_is_open or plan.startswith("open"):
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
            if r.get("corridor_side") in ("left", "right"):
                r["corridor_side"] = "right" if r["corridor_side"] == "left" else "left"
            if "hall" in r:
                r["hall"] = (U - r["hall"][1], U - r["hall"][0])
            if r.get("exterior_side") == "left":
                r["exterior_side"] = "right"
        extra_spares = [(fl, (U - su1, U - su0, sv0, sv1)) for fl, (su0, su1, sv0, sv1) in extra_spares]

    rooms = enforce_room_ratios(fit_bathrooms(split_suites(rooms)))
    rooms = reclaim_unused_spaces(rooms, U, V, extra_spares)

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
    blocked = []
    for p in floor_pillars:
        half_u = p.get("du", PILLAR_SIZE_M) / 2.0
        half_v = p.get("dv", PILLAR_SIZE_M) / 2.0
        half_perp = half_v if along_u else half_u
        half_along = half_u if along_u else half_v
        perp = abs(p["v"] - fixed) if along_u else abs(p["u"] - fixed)
        if perp <= half_perp + 0.08:
            pos = p["u"] if along_u else p["v"]
            b0, b1 = pos - half_along - jamb, pos + half_along + jamb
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
    """Return list of any door/window vs pillar overlaps, door vs window overlaps,
    or pillars intruding into corridors or front gates."""
    eps = 0.005
    problems = []
    pillars = data.get("pillars") or []
    for r in data["rooms"]:
        fl = r["floor"]
        fps = [p for p in pillars if fl in (p.get("floors") or [1])]
        wall_ops = {}
        for kind in ("doors", "windows"):
            for op in r.get(kind) or []:
                a_pt, b_pt, _ = opening_points(r, op)
                horiz = abs(a_pt[1] - b_pt[1]) < 1e-4
                if horiz:
                    y = a_pt[1]
                    x0, x1 = sorted((a_pt[0], b_pt[0]))
                    seg = ("h", y, x0, x1)
                else:
                    x = a_pt[0]
                    y0, y1 = sorted((a_pt[1], b_pt[1]))
                    seg = ("v", x, y0, y1)
                if "x1" not in op:
                    wall_ops.setdefault(op["wall"], []).append((op["offset"], op["offset"] + op["width"], op["id"]))
                for p in fps:
                    half_x = float(p.get("width", p.get("size", 0.3))) / 2.0
                    half_y = float(p.get("height", p.get("size", 0.3))) / 2.0
                    px0, px1 = p["x"] - half_x, p["x"] + half_x
                    py0, py1 = p["y"] - half_y, p["y"] + half_y
                    hit = (
                        (py0 - eps <= seg[1] <= py1 + eps and seg[3] > px0 + eps and seg[2] < px1 - eps)
                        if seg[0] == "h"
                        else (px0 - eps <= seg[1] <= px1 + eps and seg[3] > py0 + eps and seg[2] < py1 - eps)
                    )
                    if hit:
                        problems.append(f"{op['id']} hits {p['id']} (F{fl} {r['type']} {op['wall']})")
        for wall, ops in wall_ops.items():
            ops.sort()
            for i in range(len(ops) - 1):
                if ops[i][1] > ops[i + 1][0] + eps:
                    problems.append(f"{ops[i][2]} overlaps {ops[i + 1][2]} on {r['id']} {wall}")
        if r["type"] == "corridor":
            for p in fps:
                half_x = float(p.get("width", p.get("size", 0.3))) / 2.0
                half_y = float(p.get("height", p.get("size", 0.3))) / 2.0
                px0, px1 = p["x"] - half_x, p["x"] + half_x
                py0, py1 = p["y"] - half_y, p["y"] + half_y
                if (min(px1, r["x"] + r["width"]) - max(px0, r["x"]) > 0.015
                        and min(py1, r["y"] + r["height"]) - max(py0, r["y"]) > 0.015):
                    problems.append(f"{p['id']} intrudes into corridor {r['id']} (F{fl})")
    return problems

def compute_pillars_local(local, U, V, n_floors):
    """Compute an orthogonal Indian-practice RCC column grid in local (u, v) metres.
    - Shared X-Y grid lines (min gap ~2.2 m) avoid overlapping isolated footings across corridors.
    - Every column runs continuously from Floor 1 (no floating columns; IS 1893 / IS 13920).
    - Upper-floor non-load-bearing interior partitions sit on slab/secondary beams rather than
      dropping transfer columns inside ground-floor rooms; transfer columns are only added if an
      upper-floor perimeter/cantilever exceeds 1.5 m or a primary span exceeds 5.8 m.
    - Staircase bays are explicitly anchored at their corners.
    - Rectangular column cross-sections scale with floor count and perimeter columns are inset
      flush inside the buildable walls."""
    eps = 0.12
    col_short, col_long = column_section_m(n_floors)
    floors_map = {}
    for r in local:
        floors_map.setdefault(r["floor"], []).append(r)

    def room_interior(f, u, v):
        for r in floors_map.get(f, ()):
            for ru0, ru1, rv0, rv1 in _room_local_rects(r):
                if ru0 + eps < u < ru1 - eps and rv0 + eps < v < rv1 - eps:
                    return r
        return None

    def on_any_wall(f, u, v):
        for r in floors_map.get(f, ()):
            for ru0, ru1, rv0, rv1 in _room_local_rects(r):
                on_u = (abs(u - ru0) <= eps or abs(u - ru1) <= eps) and (rv0 - eps <= v <= rv1 + eps)
                on_v = (abs(v - rv0) <= eps or abs(v - rv1) <= eps) and (ru0 - eps <= u <= ru1 + eps)
                if on_u or on_v:
                    return True
        return False

    def inside_garage_front(u, v):
        if v > 0.35:
            return False
        for r in floors_map.get(1, ()):
            if r["type"] in ("garage", "garden", "corridor") and r["v0"] < 0.1:
                pad = 0.05 if r["type"] == "corridor" else 0.15
                if r["u0"] + pad < u < r["u1"] - pad:
                    return True
        return False

    def is_partition_room(r):
        return r["type"] in ("dressing", "store") or r.get("ensuite") or r.get("via") == "dressing"

    def cluster_coords(vals, tol=0.16):
        out_vals = []
        for val in sorted(vals):
            if not out_vals or val - out_vals[-1] > tol:
                out_vals.append(val)
        return out_vals

    # 1. Build shared primary U-grid lines across [0, U]
    raw_u = []
    for r in local:
        if is_partition_room(r) or r.get("is_exterior"):
            continue
        if r["type"] in ("corridor", "staircase") or r.get("col") is not None:
            raw_u.extend([round(r["u0"], 3), round(r["u1"], 3)])
    cand_u = [u for u in cluster_coords(raw_u) if 0.2 < u < U - 0.2]

    def score_u(u, ua, ub):
        wall_len = 0.0
        for r in local:
            if is_partition_room(r):
                continue
            if abs(r["u0"] - u) <= eps or abs(r["u1"] - u) <= eps:
                wall_len += (r["v1"] - r["v0"])
        f1_cuts = sum(
            (r["v1"] - r["v0"])
            for r in floors_map.get(1, ())
            if r["u0"] + eps < u < r["u1"] - eps and not is_partition_room(r)
        )
        gar_pen = 1 if inside_garage_front(u, 0.0) else 0
        max_sub = max(u - ua, ub - u)
        over_clear = max(0.0, max_sub - MAX_CLEAR_SPAN_M)
        return (gar_pen, f1_cuts > 0.2, over_clear > 0.05, round(over_clear, 2), round(f1_cuts, 2), round(max_sub, 2), -round(wall_len, 2))

    u_lines = [0.0, round(U, 3)]
    locked_u = set()
    while True:
        gaps = [(u_lines[i + 1] - u_lines[i], u_lines[i], u_lines[i + 1])
                for i in range(len(u_lines) - 1)
                if (u_lines[i], u_lines[i + 1]) not in locked_u]
        if not gaps:
            break
        span, ua, ub = max(gaps)
        if span <= MAX_SPAN_M + 0.05:
            break
        mid = (ua + ub) / 2.0
        min_gap = MIN_ECON_BAY_M if span <= MAX_ECON_SPAN_M + 0.05 else MIN_GRID_GAP_M
        cands = [u for u in cand_u if ua + min_gap <= u <= ub - min_gap]
        if cands:
            pick = min(cands, key=lambda u: (*score_u(u, ua, ub), abs(u - mid)))
            u_lines.append(pick)
            u_lines.sort()
        elif span <= MAX_CLEAR_SPAN_M + 0.05:
            locked_u.add((ua, ub))
        else:
            relaxed = [u for u in cand_u if ua + 1.5 <= u <= ub - 1.5 and not inside_garage_front(u, 0.0)]
            if relaxed:
                pick = min(relaxed, key=lambda u: (*score_u(u, ua, ub), abs(u - mid)))
            else:
                pick = round(mid, 3)
                if inside_garage_front(pick, 0.0):
                    locked_u.add((ua, ub))
                    continue
            u_lines.append(pick)
            u_lines.sort()

    # 2. Build shared primary V-grid lines across [0, V]
    raw_v = []
    stair_vs = set()
    for r in local:
        if is_partition_room(r):
            continue
        raw_v.extend([round(r["v0"], 3), round(r["v1"], 3)])
        if r["type"] == "staircase":
            stair_vs.add(round(r["v0"], 3))
            stair_vs.add(round(r["v1"], 3))
    cand_v = [v for v in cluster_coords(raw_v) if 0.2 < v < V - 0.2]

    def score_v(v):
        int_hits = sum(1 for u in u_lines if room_interior(1, u, v) is not None)
        wall_hits = sum(1 for u in u_lines if on_any_wall(1, u, v))
        is_stair = 1 if any(abs(v - sv) <= eps for sv in stair_vs) else 0
        horiz_len = 0.0
        for r in local:
            if is_partition_room(r):
                continue
            if abs(r["v0"] - v) <= eps or abs(r["v1"] - v) <= eps:
                horiz_len += (r["u1"] - r["u0"])
        return (int_hits, -wall_hits, -is_stair, -round(horiz_len, 2))

    v_lines = [0.0, round(V, 3)]
    locked_v = set()
    while True:
        gaps = [(v_lines[i + 1] - v_lines[i], v_lines[i], v_lines[i + 1])
                for i in range(len(v_lines) - 1)
                if (v_lines[i], v_lines[i + 1]) not in locked_v]
        if not gaps:
            break
        span, va, vb = max(gaps)
        if span <= MAX_SPAN_M + 0.05:
            break
        mid = (va + vb) / 2.0
        min_gap_v = MIN_ECON_BAY_M if span <= MAX_ECON_SPAN_M + 0.05 else MIN_GRID_GAP_M
        cands = [v for v in cand_v if va + min_gap_v <= v <= vb - min_gap_v]
        if cands:
            pick = min(cands, key=lambda v: (*score_v(v), abs(v - mid)))
            v_lines.append(pick)
            v_lines.sort()
        elif span <= MAX_CLEAR_SPAN_M + 0.05:
            locked_v.add((va, vb))
        else:
            relaxed = [v for v in cand_v if va + 1.5 <= v <= vb - 1.5]
            pick = min(relaxed, key=lambda v: (*score_v(v), abs(v - mid))) if relaxed else round(mid, 3)
            v_lines.append(pick)
            v_lines.sort()

    # 3. Populate orthogonal grid pillars
    pillars = {}

    def add(u, v, top_floor, kind, note="", priority=1, merge_dist=0.55):
        u = max(0.0, min(U, round(u, 3)))
        v = max(0.0, min(V, round(v, 3)))
        key = next(((pu, pv) for (pu, pv) in pillars if math.hypot(pu - u, pv - v) <= merge_dist), None)
        if key is None:
            pillars[(u, v)] = {
                "u_raw": u, "v_raw": v, "top_floor": top_floor,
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

    # Outer corners first
    for u in (0.0, round(U, 3)):
        for v in (0.0, round(V, 3)):
            add(u, v, n_floors, "corner", "Main corner column anchored from Floor 1", priority=4)

    # Orthogonal X-Y grid intersections
    for ui, u in enumerate(u_lines):
        for vi, v in enumerate(v_lines):
            if (u in (0.0, round(U, 3))) and (v in (0.0, round(V, 3))):
                continue
            if inside_garage_front(u, v):
                continue
            in1 = room_interior(1, u, v)
            if in1 is not None:
                # Try snapping slightly along v to an existing wall at this u_line to stay out of rooms
                snapped = None
                wall_vs_at_u = sorted({
                    round(rv, 3) for r in floors_map.get(1, ())
                    if (abs(r["u0"] - u) <= eps or abs(r["u1"] - u) <= eps) and not is_partition_room(r)
                    for rv in (r["v0"], r["v1"])
                })
                va_prev = v_lines[vi - 1] if vi > 0 else 0.0
                vb_next = v_lines[vi + 1] if vi + 1 < len(v_lines) else V
                snap_cands = [
                    wv for wv in wall_vs_at_u
                    if abs(wv - v) <= 0.75
                    and wv - va_prev >= 1.4 and vb_next - wv >= 1.4
                    and wv - va_prev <= MAX_CLEAR_SPAN_M + 0.05
                    and vb_next - wv <= MAX_CLEAR_SPAN_M + 0.05
                    and room_interior(1, u, wv) is None
                ]
                if snap_cands:
                    snapped = min(snap_cands, key=lambda wv: abs(wv - v))
                    add(u, snapped, n_floors, "grid",
                        "Primary orthogonal RCC frame column from Floor 1", priority=3)
                    continue
                # If omitting this interior point keeps adjacent spans <= MAX_CLEAR_SPAN_M, omit it
                u_span_without = (u_lines[ui + 1] - u_lines[ui - 1]) if (0 < ui < len(u_lines) - 1) else 1e9
                v_span_without = (vb_next - va_prev) if (0 < vi < len(v_lines) - 1) else 1e9
                if u_span_without <= MAX_CLEAR_SPAN_M + 0.05 and v_span_without <= MAX_CLEAR_SPAN_M + 0.05:
                    continue
                below_name = ROOMS[in1["type"]][0].lower()
                add(u, v, n_floors, "transfer" if n_floors > 1 else "grid",
                    f"Long-span frame column (> {MAX_CLEAR_SPAN_M:g} m) inside Floor 1 {below_name}",
                    priority=4)
            else:
                on_perim = (u <= 1e-4 or u >= U - 1e-4 or v <= 1e-4 or v >= V - 1e-4)
                note = ("Perimeter frame column anchored from Floor 1" if on_perim
                        else "Primary orthogonal RCC frame column from Floor 1")
                add(u, v, n_floors, "grid", note, priority=3)

    # 4. Anchor staircase bays (supports landing beams & waist slabs)
    for r in local:
        if r["type"] != "staircase":
            continue
        st_top = n_floors if (r.get("stair_role") in MAIN_STAIR_ROLES) else r["floor"]
        if r.get("stair_leg") == 2:
            # Leg 2 shares inner landing with Leg 1; only anchor far corners if cantilever > MAX_CANTILEVER_M
            far_u = r["u1"] if r.get("exterior_side") == "left" else r["u0"]
            corners = [(far_u, r["v0"]), (far_u, r["v1"])]
            for cu, cv in corners:
                if inside_garage_front(cu, cv):
                    continue
                near_d = min((math.hypot(p["u_raw"] - cu, p["v_raw"] - cv) for p in pillars.values()), default=1e9)
                if near_d > MAX_CANTILEVER_M and room_interior(1, cu, cv) is None:
                    add(cu, cv, st_top, "grid", "Staircase core column (supports landing beam & waist slab)",
                        priority=3, merge_dist=0.65)
            continue
        for cu in (r["u0"], r["u1"]):
            for cv in (r["v0"], r["v1"]):
                if inside_garage_front(cu, cv):
                    continue
                # If an existing grid column is already close, tag it as also anchoring the staircase
                near_key = min(
                    pillars.keys(),
                    key=lambda k_: math.hypot(k_[0] - cu, k_[1] - cv),
                    default=None,
                )
                if near_key is not None and math.hypot(near_key[0] - cu, near_key[1] - cv) <= 0.85:
                    p = pillars[near_key]
                    p["top_floor"] = max(p["top_floor"], st_top)
                    if "staircase" not in " ".join(p["notes"]).lower():
                        p["notes"].append("Anchors staircase bay")
                    continue
                if room_interior(1, cu, cv) is None:
                    add(cu, cv, st_top, "grid", "Staircase core column (supports landing beam & waist slab)",
                        priority=3, merge_dist=0.55)

    # 5. Upper-floor structural overhang check (only if an upper perimeter/cantilever exceeds 1.5 m)
    if n_floors > 1:
        for f in range(n_floors, 1, -1):
            seen_pts = {(round(u, 3), round(v, 3))
                        for r in floors_map.get(f, ())
                        if not is_partition_room(r)
                        for u in (r["u0"], r["u1"]) for v in (r["v0"], r["v1"])}
            for u, v in sorted(seen_pts):
                if room_interior(f - 1, u, v) is None and not on_any_wall(f - 1, u, v):
                    near_d = min((math.hypot(p["u_raw"] - u, p["v_raw"] - v) for p in pillars.values()), default=1e9)
                    if near_d > MAX_CANTILEVER_M + 0.05 and not inside_garage_front(u, v):
                        add(u, v, f, "transfer",
                            f"Supports Floor {f} overhang (> {MAX_CANTILEVER_M:g} m cantilever, anchored from Floor 1)",
                            priority=5, merge_dist=0.65)

    # 6. Orient rectangular columns & inset perimeter columns flush inside buildable walls
    avg_u = U / max(len(u_lines) - 1, 1)
    avg_v = V / max(len(v_lines) - 1, 1)
    out = sorted(pillars.values(), key=lambda p: (round(p["v_raw"], 2), round(p["u_raw"], 2)))

    for p in out:
        u_raw, v_raw = p["u_raw"], p["v_raw"]
        on_left = u_raw <= 1e-4
        on_right = u_raw >= U - 1e-4
        on_front = v_raw <= 1e-4
        on_back = v_raw >= V - 1e-4

        if (on_left or on_right) and not (on_front or on_back):
            du, dv = col_short, col_long
        elif (on_front or on_back) and not (on_left or on_right):
            du, dv = col_long, col_short
        else:
            du, dv = (col_long, col_short) if avg_u >= avg_v else (col_short, col_long)

        # Inset perimeter column centers inward by half their dimension so they sit flush inside walls
        if on_left:
            u_ins = du / 2.0
        elif on_right:
            u_ins = U - du / 2.0
        else:
            u_ins = u_raw

        if on_front:
            v_ins = dv / 2.0
        elif on_back:
            v_ins = V - dv / 2.0
        else:
            v_ins = v_raw

        corrs = [r for r in local if r["type"] == "corridor" and r["floor"] <= p["top_floor"]]
        for _pass in range(2):
            for c in corrs:
                if (u_ins + du / 2.0 > c["u0"] + 0.005 and u_ins - du / 2.0 < c["u1"] - 0.005
                        and v_ins + dv / 2.0 > c["v0"] + 0.005 and v_ins - dv / 2.0 < c["v1"] - 0.005):
                    is_horiz = (c["u1"] - c["u0"]) > (c["v1"] - c["v0"])
                    if is_horiz:
                        cand_front = c["v0"] - dv / 2.0
                        cand_back = c["v1"] + dv / 2.0
                        if cand_front >= dv / 2.0 - 1e-4 and (abs(v_ins - c["v0"]) <= abs(v_ins - c["v1"]) or cand_back > V - dv / 2.0 + 1e-4):
                            v_ins = cand_front
                        elif cand_back <= V - dv / 2.0 + 1e-4:
                            v_ins = cand_back
                        elif u_ins <= c["u0"] + 0.35 and c["u0"] >= du:
                            u_ins = c["u0"] - du / 2.0
                        elif u_ins >= c["u1"] - 0.35 and c["u1"] <= U - du:
                            u_ins = c["u1"] + du / 2.0
                    else:
                        cand_left = c["u0"] - du / 2.0
                        cand_right = c["u1"] + du / 2.0
                        if cand_left >= du / 2.0 - 1e-4 and (abs(u_ins - c["u0"]) <= abs(u_ins - c["u1"]) or cand_right > U - du / 2.0 + 1e-4):
                            u_ins = cand_left
                        elif cand_right <= U - du / 2.0 + 1e-4:
                            u_ins = cand_right
                        elif v_ins <= c["v0"] + 0.35 and c["v0"] >= dv:
                            v_ins = c["v0"] - dv / 2.0
                        elif v_ins >= c["v1"] - 0.35 and c["v1"] <= V - dv:
                            v_ins = c["v1"] + dv / 2.0

        u_ins = max(du / 2.0, min(U - du / 2.0, u_ins))
        v_ins = max(dv / 2.0, min(V - dv / 2.0, v_ins))

        in1 = room_interior(1, u_raw, v_raw)
        p["u"] = round(u_ins, 3)
        p["v"] = round(v_ins, 3)
        p["du"] = round(du, 3)
        p["dv"] = round(dv, 3)
        p["inside_ground_room"] = in1["type"] if in1 else None
        p["floors"] = list(range(1, p["top_floor"] + 1))
        p["grounded"] = True
        p["reason"] = "; ".join(p["notes"]) if p["notes"] else "Structural RCC column"

    clean_out = []
    for p in out:
        pu0, pu1 = p["u"] - p["du"] / 2.0, p["u"] + p["du"] / 2.0
        pv0, pv1 = p["v"] - p["dv"] / 2.0, p["v"] + p["dv"] / 2.0
        hits_corr = any(
            r["type"] == "corridor" and r["floor"] <= p["top_floor"]
            and min(pu1, r["u1"]) - max(pu0, r["u0"]) > 0.01
            and min(pv1, r["v1"]) - max(pv0, r["v0"]) > 0.01
            for r in local
        )
        hits_gate = any(
            r["floor"] == 1 and r["type"] in ("garage", "garden", "corridor") and r["v0"] < 0.1
            and pv0 < 0.15 and min(pu1, r["u1"] - 0.05) - max(pu0, r["u0"] + 0.05) > 0.05
            for r in local
        )
        if not hits_corr and not hits_gate:
            clean_out.append(p)
    return clean_out

def connect_rooms(rooms, U, V, pillars_local=()):
    """Without a corridor, join rooms through shared walls, preferring to walk through
    living spaces rather than bedrooms or bathrooms, avoiding structural pillars."""
    cost = {"dressing": 1, "living_room": 1, "dining": 1, "staircase": 1, "garden": 2, "kitchen": 3, "study": 6,
            "store": 8, "bedroom": 20, "master_bedroom": 20}

    def shared(a, b):
        best_seg = None
        best_len = 0.0
        for au0, au1, av0, av1 in _room_local_rects(a):
            for bu0, bu1, bv0, bv1 in _room_local_rects(b):
                for edge_a, edge_b, lo, hi, is_u in (
                    (au0, bu1, max(av0, bv0), min(av1, bv1), True),
                    (au1, bu0, max(av0, bv0), min(av1, bv1), True),
                    (av0, bv1, max(au0, bu0), min(au1, bu1), False),
                    (av1, bv0, max(au0, bu0), min(au1, bu1), False),
                ):
                    if abs(edge_a - edge_b) < 1e-4 and hi - lo >= 0.7 and (hi - lo) > best_len:
                        best_len = hi - lo
                        best_seg = ((edge_a, lo), (edge_a, hi)) if is_u else ((lo, edge_a), (hi, edge_a))
        return best_seg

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
            min_w = 0.55 if t != "garage" else 1.5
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
        if r["floor"] == 1 and not r.get("is_branch") and r.get("ext_front", v0 < 1e-6):
            add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        return out
    if t == "garage":
        if r.get("ext_front", v0 < 1e-6):
            gate_w = min(2.6, max(1.6, (u1 - u0) * 0.82))
            add("door", "front", gate_w, door_h, prefer="center")
        return out
    if t == "garden":
        if r.get("ext_front", v0 < 1e-6):
            add("door", "front", min(1.8, (u1 - u0) * 0.7), door_h, prefer="center")
        if not r.get("open"):
            inner_g = r.get("corridor_side") or ("right" if (r.get("ext_left") and not r.get("ext_right")) else "left")
            add("door", inner_g, 0.9, door_h, prefer="auto")
        return out
    if "hall" in r:
        add("door", "front", 1.1, door_h, prefer="center", is_main_entry=True)
        add("door", "back", 0.9, door_h, prefer="center", range_override=(r["hall"][0], r["hall"][1]))
        for side, edge in (("left", r.get("ext_left", False)), ("right", r.get("ext_right", False))):
            if edge:
                add("window", side, 1.8, min(1.2, wall_h - 0.9), 0.9, prefer="center")
        if r.get("ext_front", v0 < 1e-6) and (u1 - u0) >= 3.6:
            add("window", "front", 1.5, min(1.2, wall_h - 0.9), 0.9, prefer="center")
        return out

    inner = r.get("corridor_side") or ("right" if (r.get("ext_left") and not r.get("ext_right")) else "left")
    if not r.get("open") and not r.get("ensuite"):
        door_rng = None
        if inner in ("left", "right") and ("door_v_min" in r or "door_v_max" in r):
            d0 = max(v0, r.get("door_v_min", v0))
            d1 = min(v1, r.get("door_v_max", v1))
            if d1 - d0 >= 0.65:
                door_rng = (d0, d1)
        elif inner in ("front", "back") and ("door_u_min" in r or "door_u_max" in r):
            d0 = max(u0, r.get("door_u_min", u0))
            d1 = min(u1, r.get("door_u_max", u1))
            if d1 - d0 >= 0.65:
                door_rng = (d0, d1)
        add("door", inner, 0.75 if t == "bathroom" else 0.9, door_h, prefer="auto", range_override=door_rng)
    if t == "balcony":
        return out

    width = {"bathroom": 0.6, "staircase": 1.0}.get(t, 1.5)
    width *= {"modern": 1.15, "traditional": 1.0, "minimalist": 0.95, "tropical": 1.25}[inp["architectural_style"]]
    outer = []
    is_poly = bool(r.get("local_rects") and len(r["local_rects"]) > 1)
    if (u0 < 1e-6) if is_poly else r.get("ext_left", u0 < 1e-6):
        outer.append("left")
    if (u1 > U - 1e-6) if is_poly else r.get("ext_right", u1 > U - 1e-6):
        outer.append("right")
    if (v0 < 1e-6) if is_poly else r.get("ext_front", v0 < 1e-6):
        outer.append("front")
    if (v1 > V - 1e-6) if is_poly else r.get("ext_back", v1 > V - 1e-6):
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


def _merge_rect_into_room(r, sp, U, V):
    """Merge rectangle sp=(u0, u1, v0, v1) into room r (flush if aligned, else L-shape local_rects)."""
    su0, su1, sv0, sv1 = sp
    rects = list(_room_local_rects(r))
    merged_flush = False
    for idx, (ru0, ru1, rv0, rv1) in enumerate(rects):
        if abs(ru0 - su0) < 1e-4 and abs(ru1 - su1) < 1e-4 and (abs(rv1 - sv0) < 1e-4 or abs(sv1 - rv0) < 1e-4):
            rects[idx] = (ru0, ru1, min(rv0, sv0), max(rv1, sv1))
            merged_flush = True
            break
        if abs(rv0 - sv0) < 1e-4 and abs(rv1 - sv1) < 1e-4 and (abs(ru1 - su0) < 1e-4 or abs(su1 - ru0) < 1e-4):
            rects[idx] = (min(ru0, su0), max(ru1, su1), rv0, rv1)
            merged_flush = True
            break
    if merged_flush:
        if len(rects) == 1:
            r["u0"], r["u1"], r["v0"], r["v1"] = rects[0]
            r.pop("local_rects", None)
        else:
            r["local_rects"] = rects
    else:
        rects.append(sp)
        rects.sort(key=lambda rc: -((rc[1] - rc[0]) * (rc[3] - rc[2])))
        r["u0"], r["u1"], r["v0"], r["v1"] = rects[0]
        r["local_rects"] = rects
    if su0 < 1e-6:
        r["ext_left"] = True
    if abs(su1 - U) < 1e-6:
        r["ext_right"] = True
    if sv0 < 1e-6:
        r["ext_front"] = True
    if abs(sv1 - V) < 1e-6:
        r["ext_back"] = True


def merge_extra_stores(local, inp, U=None, V=None):
    """Only keep the store rooms that were asked for; join any other into a neighbouring room
    (never into or converted into a corridor, so corridors stay narrow passages)."""
    rank = ("dressing", "living_room", "dining", "study", "kitchen", "bedroom", "master_bedroom", "bathroom", "balcony")
    plan = inp.get("floor_configs") or []
    if U is None and local:
        U = max(r["u1"] for r in local)
    if V is None and local:
        V = max(r["v1"] for r in local)
    for floor in {r["floor"] for r in local}:
        want = plan[floor - 1].get("store_rooms", 0) if floor <= len(plan) else 0
        stores = sorted((r for r in local if r["type"] == "store" and r["floor"] == floor),
                        key=lambda r: -(r["u1"] - r["u0"]) * (r["v1"] - r["v0"]))
        for st in stores[want:]:
            options = []
            for r in local:
                if r["floor"] != floor or r["type"] not in rank or r.get("local_rects"):
                    continue
                for a, b in (("u", "v"), ("v", "u")):
                    if abs(r[a + "0"] - st[a + "0"]) < 0.02 and abs(r[a + "1"] - st[a + "1"]) < 0.02:
                        for mine, theirs in (("0", "1"), ("1", "0")):
                            if abs(r[b + mine] - st[b + theirs]) < 0.02:
                                options.append((rank.index(r["type"]), len(options), r, b + mine, st[b + mine]))
            if options:
                _, _, room, key, value = min(options, key=lambda o: o[:2])
                room[key] = value
                if key == "u0" and value < 1e-6:
                    room["ext_left"] = True
                elif key == "u1" and U is not None and abs(value - U) < 1e-6:
                    room["ext_right"] = True
                elif key == "v0" and value < 1e-6:
                    room["ext_front"] = True
                elif key == "v1" and V is not None and abs(value - V) < 1e-6:
                    room["ext_back"] = True
                local.remove(st)
            else:
                su0, su1, sv0, sv1 = st["u0"], st["u1"], st["v0"], st["v1"]
                adj = []
                for r in local:
                    if r["floor"] != floor or r is st or r["type"] not in rank:
                        continue
                    for ru0, ru1, rv0, rv1 in _room_local_rects(r):
                        ov_u = min(ru1, su1) - max(ru0, su0)
                        ov_v = min(rv1, sv1) - max(rv0, sv0)
                        if ((abs(rv1 - sv0) < 0.02 or abs(sv1 - rv0) < 0.02) and ov_u >= 0.4) or (
                                (abs(ru1 - su0) < 0.02 or abs(su1 - ru0) < 0.02) and ov_v >= 0.4):
                            adj.append((rank.index(r["type"]), -max(ov_u, ov_v), r))
                            break
                if adj:
                    adj.sort(key=lambda x: x[:2])
                    _merge_rect_into_room(adj[0][2], (su0, su1, sv0, sv1), U or 0.0, V or 0.0)
                    local.remove(st)
                else:
                    st["type"] = "dressing"


def tidy_pillars(pillars, local, U, V):
    """Move columns that stand in the middle of a small room to its nearest edge or corner."""
    def bad(p, u, v):
        pu0, pu1 = u - p["du"] / 2.0, u + p["du"] / 2.0
        pv0, pv1 = v - p["dv"] / 2.0, v + p["dv"] / 2.0
        for r in local:
            if r["floor"] > p["top_floor"] or r.get("is_exterior"):
                continue
            if r["type"] == "corridor":
                if min(pu1, r["u1"]) - max(pu0, r["u0"]) > 0.01 and min(pv1, r["v1"]) - max(pv0, r["v0"]) > 0.01:
                    return r
                continue
            w, d = r["u1"] - r["u0"], r["v1"] - r["v0"]
            if min(w, d) > MAX_SPAN_M and w * d >= 30:
                continue
            if (r["u0"] + p["du"] / 2 + 0.05 < u < r["u1"] - p["du"] / 2 - 0.05
                    and r["v0"] + p["dv"] / 2 + 0.05 < v < r["v1"] - p["dv"] / 2 - 0.05):
                return r
        return None

    kept = []
    for p in pillars:
        room = bad(p, p["u"], p["v"])
        if room:
            spots = [(u, v) for u in (room["u0"], p["u"], room["u1"]) for v in (room["v0"], p["v"], room["v1"])]
            spots = [(min(max(u, p["du"] / 2), U - p["du"] / 2), min(max(v, p["dv"] / 2), V - p["dv"] / 2))
                     for u, v in spots]
            spots = [s for s in spots if not bad(p, *s)]
            if not spots:
                continue
            p["u"], p["v"] = (round(c, 3) for c in min(spots, key=lambda s: math.dist(s, (p["u"], p["v"]))))
        if all(math.dist((p["u"], p["v"]), (q["u"], q["v"])) > 0.45 for q in kept):
            kept.append(p)
    return kept


def stair_to_front(local):
    """Same layout with the inside stair (and its column) flipped front to back, or None."""
    stairs = [r for r in local if r["type"] == "staircase"]
    if not stairs or any(r.get("is_exterior") for r in stairs):
        return None
    u0, u1, top = stairs[0]["u0"], stairs[0]["u1"], stairs[0]["v1"]
    out = copy.deepcopy(local)
    column = [r for r in out if r["u1"] > u0 + 0.02 and r["u0"] < u1 - 0.02]
    if any(r["u0"] < u0 - 0.02 or r["u1"] > u1 + 0.02 or r["v1"] > top + 0.02
           or r["type"] in ("garage", "corridor") or r.get("local_rects")
           for r in column):
        return None
    low = min(r["v0"] for r in column)
    for r in column:
        r["v0"], r["v1"] = low + top - r["v1"], low + top - r["v0"]
        r["ext_front"], r["ext_back"] = r.get("ext_back", False), r.get("ext_front", False)
        if r.get("suite_door_walls"):
            r["suite_door_walls"] = [((p[0], low + top - p[1]), (q[0], low + top - q[1]), w, t)
                                     for p, q, w, t in r["suite_door_walls"]]
    return out


WALL_M = {"hot": (0.30, 0.115), "humid": (0.23, 0.115), "rainy": (0.30, 0.115), "cold": (0.35, 0.15)}


def trim_corridors(local, inp, U, V, trim_mode="both"):
    """Allow corridors to start behind front rooms and/or stop short of the extreme rear end
    whenever all doors and cross-corridors stay cleanly reachable, while keeping every
    corridor strictly passage-proportioned (never squarish)."""
    if trim_mode == "full":
        return local

    def needs_spine_door(r, fl):
        if r["type"] in ("corridor", "garage"):
            return False
        if r.get("ensuite") or r.get("open"):
            return False
        if r.get("stair_leg") == 2:
            return False
        if r.get("is_exterior") and r.get("stair_role") == "terrace" and fl == 1:
            return False
        if r.get("via") in ("bedroom", "dressing", "living_room"):
            return False
        if r.get("corridor_side") in ("front", "back"):
            return False
        return True

    def touches_spine(r, hu0, hu1, cv0, cv1):
        for ru0, ru1, rv0, rv1 in _room_local_rects(r):
            if (abs(ru1 - hu0) < 1e-4 or abs(ru0 - hu1) < 1e-4) and min(rv1, cv1) - max(rv0, cv0) > 0.35:
                return True
        return False

    def wall_overlap_with_spine(r, hu0, hu1, lo_v, hi_v):
        best = 0.0
        for ru0, ru1, rv0, rv1 in _room_local_rects(r):
            if abs(ru1 - hu0) < 1e-4 or abs(ru0 - hu1) < 1e-4:
                best = max(best, min(rv1, hi_v) - max(rv0, lo_v))
        return best

    rear_expand_rank = {
        "master_bedroom": 0, "bedroom": 1, "living_room": 2, "balcony": 3,
        "study": 4, "dining": 5, "kitchen": 6, "store": 7, "dressing": 8,
    }
    front_f1_rank = {"living_room": 0, "dining": 1}
    front_up_rank = {
        "balcony": 0, "living_room": 1, "master_bedroom": 2, "bedroom": 3,
        "study": 4, "dining": 5, "kitchen": 6, "store": 7,
    }

    for fl in sorted({r["floor"] for r in local}):
        fl_items = [r for r in local if r["floor"] == fl]
        spines = [r for r in fl_items if r["type"] == "corridor" and r.get("is_spine") and not r.get("is_branch")]
        if not spines:
            continue
        corr = spines[0]
        hu0, hu1 = corr["u0"], corr["u1"]
        w_corr = hu1 - hu0
        min_len = max(CORRIDOR_MIN_LENGTH_M + 0.1, (CORRIDOR_MIN_ASPECT + 0.15) * w_corr)
        branches = [r for r in fl_items if r["type"] == "corridor" and r is not corr]
        has_hall_f1 = (fl == 1 and any("hall" in r for r in fl_items))

        # --- Step A: Rear trimming (stop corridor before extreme rear end V) ---
        if trim_mode in ("rear", "both") and corr["v1"] - corr["v0"] > min_len + 0.8:
            has_back_bal = any(
                r["type"] == "balcony" and abs(r["v0"] - corr["v1"]) < 1e-4
                and min(r["u1"], hu1) - max(r["u0"], hu0) > 0.4
                for r in fl_items
            )
            if not has_back_bal:
                flush_cands = []
                for r in fl_items:
                    if r is corr or r["type"] not in rear_expand_rank or r.get("local_rects"):
                        continue
                    if abs(r["v1"] - corr["v1"]) > 1e-4:
                        continue
                    on_left = abs(r["u1"] - hu0) < 1e-4
                    on_right = abs(r["u0"] - hu1) < 1e-4
                    if not (on_left or on_right):
                        continue
                    v_cut = r["v0"]
                    if v_cut - corr["v0"] < min_len - 1e-4:
                        continue
                    if corr["v1"] - v_cut < 0.8:
                        continue
                    if any(b["v1"] > v_cut + 1e-4 for b in branches):
                        continue
                    new_w = (r["u1"] - r["u0"]) + w_corr
                    if r["type"] in ("dressing", "store") and new_w > 3.6:
                        continue
                    ok = True
                    for o in fl_items:
                        if o is r or o is corr or not needs_spine_door(o, fl):
                            continue
                        if touches_spine(o, hu0, hu1, corr["v0"], corr["v1"]):
                            if wall_overlap_with_spine(o, hu0, hu1, corr["v0"], v_cut) < 1.05 - 1e-4:
                                ok = False
                                break
                    if not ok:
                        continue
                    if needs_spine_door(r, fl) and w_corr < 0.85:
                        continue
                    flush_cands.append((
                        1 if r.get("ensuite") else 0,
                        rear_expand_rank[r["type"]],
                        -(corr["v1"] - v_cut),
                        r,
                        on_left,
                    ))

                if flush_cands:
                    flush_cands.sort(key=lambda x: x[:3])
                    _, _, _, r_rear, on_left = flush_cands[0]
                    v_cut = r_rear["v0"]
                    if on_left:
                        r_rear["u1"] = hu1
                        if abs(hu1 - U) < 1e-6:
                            r_rear["ext_right"] = True
                    else:
                        r_rear["u0"] = hu0
                        if hu0 < 1e-6:
                            r_rear["ext_left"] = True
                    if needs_spine_door(r_rear, fl):
                        r_rear["corridor_side"] = "front"
                        r_rear["door_u_min"] = hu0
                        r_rear["door_u_max"] = hu1
                        r_rear.pop("door_v_max", None)
                        r_rear.pop("door_v_min", None)
                    corr["v1"] = v_cut
                    corr["ext_back"] = False
                    for o in fl_items:
                        if o is r_rear or o is corr:
                            continue
                        if touches_spine(o, hu0, hu1, corr["v0"], V) and o["v1"] > v_cut + 1e-4:
                            o["door_v_max"] = min(o.get("door_v_max", v_cut), v_cut)
                else:
                    req_v = corr["v0"] + min_len
                    for b in branches:
                        req_v = max(req_v, b["v1"])
                    for o in fl_items:
                        if o is corr or not needs_spine_door(o, fl):
                            continue
                        if touches_spine(o, hu0, hu1, corr["v0"], corr["v1"]):
                            o_min = max(o["v0"], corr["v0"])
                            req_v = max(req_v, min(o["v1"], o_min + 1.15))
                    if corr["v1"] - req_v >= 1.1 and req_v - corr["v0"] >= min_len - 1e-4:
                        tail = (hu0, hu1, req_v, corr["v1"])
                        reclaim_cands = []
                        for r in fl_items:
                            if r is corr or r["type"] not in rear_expand_rank or r.get("ensuite"):
                                continue
                            if wall_overlap_with_spine(r, hu0, hu1, req_v, corr["v1"]) >= 0.8:
                                reclaim_cands.append((rear_expand_rank[r["type"]], -r["v1"], r))
                        if reclaim_cands:
                            reclaim_cands.sort(key=lambda x: x[:2])
                            best_r = reclaim_cands[0][2]
                            _merge_rect_into_room(best_r, tail, U, V)
                            corr["v1"] = req_v
                            corr["ext_back"] = False
                            for o in fl_items:
                                if o is corr:
                                    continue
                                if touches_spine(o, hu0, hu1, corr["v0"], V) and o["v1"] > req_v + 1e-4:
                                    o["door_v_max"] = min(o.get("door_v_max", req_v), req_v)

        # --- Step B: Front trimming (not mandatory to start at front gate v=0) ---
        do_front_trim = (trim_mode == "both" and corr["v0"] < 1e-6 and not has_hall_f1)
        if fl > 1 and trim_mode in ("rear", "both") and corr["v0"] < 1e-6:
            do_front_trim = True
        if do_front_trim and corr["v1"] - corr["v0"] > min_len + 0.8:
            has_front_bal = any(
                r["type"] == "balcony" and abs(r["v1"] - corr["v0"]) < 1e-4
                and min(r["u1"], hu1) - max(r["u0"], hu0) > 0.4
                for r in fl_items
            )
            if not has_front_bal:
                f_rank = front_f1_rank if fl == 1 else front_up_rank
                front_cands = []
                for r in fl_items:
                    if r is corr or r["type"] not in f_rank or r.get("local_rects"):
                        continue
                    if r["v0"] > 1e-4:
                        continue
                    on_left = abs(r["u1"] - hu0) < 1e-4
                    on_right = abs(r["u0"] - hu1) < 1e-4
                    if not (on_left or on_right):
                        continue
                    v_cut = r["v1"]
                    if corr["v1"] - v_cut < min_len - 1e-4:
                        continue
                    if v_cut < 1.0:
                        continue
                    if any(b["v0"] < v_cut - 1e-4 for b in branches):
                        continue
                    ok = True
                    for o in fl_items:
                        if o is r or o is corr or not needs_spine_door(o, fl):
                            continue
                        if touches_spine(o, hu0, hu1, corr["v0"], corr["v1"]):
                            if wall_overlap_with_spine(o, hu0, hu1, v_cut, corr["v1"]) < 1.05 - 1e-4:
                                ok = False
                                break
                    if not ok:
                        continue
                    if w_corr < 0.85:
                        continue
                    front_cands.append((f_rank[r["type"]], -(v_cut), r, on_left))

                if front_cands:
                    front_cands.sort(key=lambda x: x[:2])
                    _, _, r_front, on_left = front_cands[0]
                    v_cut = r_front["v1"]
                    if on_left:
                        r_front["u1"] = hu1
                        if abs(hu1 - U) < 1e-6:
                            r_front["ext_right"] = True
                    else:
                        r_front["u0"] = hu0
                        if hu0 < 1e-6:
                            r_front["ext_left"] = True
                    if fl == 1:
                        r_front["hall"] = (hu0, hu1)
                    else:
                        r_front["corridor_side"] = "back"
                        r_front["door_u_min"] = hu0
                        r_front["door_u_max"] = hu1
                    r_front.pop("door_v_min", None)
                    r_front.pop("door_v_max", None)
                    corr["v0"] = v_cut
                    corr["ext_front"] = False
                    for o in fl_items:
                        if o is r_front or o is corr:
                            continue
                        if touches_spine(o, hu0, hu1, 0.0, corr["v1"]) and o["v0"] < v_cut - 1e-4:
                            o["door_v_min"] = max(o.get("door_v_min", v_cut), v_cut)
                elif fl > 1:
                    req_v0 = corr["v1"] - min_len
                    for b in branches:
                        req_v0 = min(req_v0, b["v0"])
                    for o in fl_items:
                        if o is corr or not needs_spine_door(o, fl):
                            continue
                        if touches_spine(o, hu0, hu1, corr["v0"], corr["v1"]):
                            o_max = min(o["v1"], corr["v1"])
                            req_v0 = min(req_v0, max(o["v0"], o_max - 1.15))
                    if req_v0 - corr["v0"] >= 1.1 and corr["v1"] - req_v0 >= min_len - 1e-4:
                        head = (hu0, hu1, corr["v0"], req_v0)
                        reclaim_cands = []
                        for r in fl_items:
                            if r is corr or r["type"] not in front_up_rank or r.get("ensuite"):
                                continue
                            if wall_overlap_with_spine(r, hu0, hu1, corr["v0"], req_v0) >= 0.8:
                                reclaim_cands.append((front_up_rank[r["type"]], r["v0"], r))
                        if reclaim_cands:
                            reclaim_cands.sort(key=lambda x: x[:2])
                            best_r = reclaim_cands[0][2]
                            _merge_rect_into_room(best_r, head, U, V)
                            corr["v0"] = req_v0
                            corr["ext_front"] = False
                            for o in fl_items:
                                if o is corr:
                                    continue
                                if touches_spine(o, hu0, hu1, 0.0, corr["v1"]) and o["v0"] < req_v0 - 1e-4:
                                    o["door_v_min"] = max(o.get("door_v_min", req_v0), req_v0)
    return local


def align_corridor_doors(local):
    """Verify every corridor-connected room points its door at an actual shared wall
    segment with a corridor on the same floor (prevents floating/wrong-side corridor doors
    after mirroring, bathroom trimming, staircase shrinking, or corridor trimming)."""
    for fl in sorted({r["floor"] for r in local}):
        fl_items = [r for r in local if r["floor"] == fl]
        fl_corrs = [r for r in fl_items if r["type"] == "corridor"]
        if not fl_corrs:
            continue
        for r in fl_items:
            if r["type"] in ("corridor", "garage") or r.get("open") or r.get("ensuite") or "hall" in r:
                continue
            if r.get("is_exterior") or r.get("via") in ("bedroom", "dressing", "living_room"):
                continue
            u0, u1, v0, v1 = r["u0"], r["u1"], r["v0"], r["v1"]
            hits = []
            for c in fl_corrs:
                cu0, cu1, cv0, cv1 = c["u0"], c["u1"], c["v0"], c["v1"]
                is_spine_rank = 0 if c.get("is_spine") else 1
                if abs(u0 - cu1) < 0.02:
                    lo, hi = max(v0, cv0), min(v1, cv1)
                    if hi - lo >= 0.65:
                        hits.append((is_spine_rank, -(hi - lo), "left", lo, hi))
                if abs(u1 - cu0) < 0.02:
                    lo, hi = max(v0, cv0), min(v1, cv1)
                    if hi - lo >= 0.65:
                        hits.append((is_spine_rank, -(hi - lo), "right", lo, hi))
                if abs(v0 - cv1) < 0.02:
                    lo, hi = max(u0, cu0), min(u1, cu1)
                    if hi - lo >= 0.65:
                        hits.append((is_spine_rank, -(hi - lo), "front", lo, hi))
                if abs(v1 - cv0) < 0.02:
                    lo, hi = max(u0, cu0), min(u1, cu1)
                    if hi - lo >= 0.65:
                        hits.append((is_spine_rank, -(hi - lo), "back", lo, hi))
            if hits:
                hits.sort()
                _, _, side, lo, hi = hits[0]
                r["corridor_side"] = side
                if side in ("left", "right"):
                    r["door_v_min"], r["door_v_max"] = lo, hi
                    r.pop("door_u_min", None)
                    r.pop("door_u_max", None)
                else:
                    r["door_u_min"], r["door_u_max"] = lo, hi
                    r.pop("door_v_min", None)
                    r.pop("door_v_max", None)
            elif r.get("local_rects") and len(r["local_rects"]) > 1:
                # If the primary rect doesn't touch a corridor, check if a secondary rect does and promote it
                for idx, (lu0, lu1, lv0, lv1) in enumerate(r["local_rects"]):
                    if idx == 0:
                        continue
                    sub_hits = []
                    for c in fl_corrs:
                        cu0, cu1, cv0, cv1 = c["u0"], c["u1"], c["v0"], c["v1"]
                        sr = 0 if c.get("is_spine") else 1
                        if abs(lu0 - cu1) < 0.02 and min(lv1, cv1) - max(lv0, cv0) >= 0.65:
                            sub_hits.append((sr, -(min(lv1, cv1) - max(lv0, cv0)), "left", max(lv0, cv0), min(lv1, cv1)))
                        if abs(lu1 - cu0) < 0.02 and min(lv1, cv1) - max(lv0, cv0) >= 0.65:
                            sub_hits.append((sr, -(min(lv1, cv1) - max(lv0, cv0)), "right", max(lv0, cv0), min(lv1, cv1)))
                        if abs(lv0 - cv1) < 0.02 and min(lu1, cu1) - max(lu0, cu0) >= 0.65:
                            sub_hits.append((sr, -(min(lu1, cu1) - max(lu0, cu0)), "front", max(lu0, cu0), min(lu1, cu1)))
                        if abs(lv1 - cv0) < 0.02 and min(lu1, cu1) - max(lu0, cu0) >= 0.65:
                            sub_hits.append((sr, -(min(lu1, cu1) - max(lu0, cu0)), "back", max(lu0, cu0), min(lu1, cu1)))
                    if sub_hits:
                        sub_hits.sort()
                        _, _, side, lo, hi = sub_hits[0]
                        r["u0"], r["u1"], r["v0"], r["v1"] = lu0, lu1, lv0, lv1
                        r["corridor_side"] = side
                        if side in ("left", "right"):
                            r["door_v_min"], r["door_v_max"] = lo, hi
                            r.pop("door_u_min", None)
                            r.pop("door_u_max", None)
                        else:
                            r["door_u_min"], r["door_u_max"] = lo, hi
                            r.pop("door_v_min", None)
                            r.pop("door_v_max", None)
                        break
            if not hits and not (r.get("local_rects") and r.get("corridor_side") and ("door_v_min" in r or "door_u_min" in r)):
                # Room is physically separated from every corridor (e.g., tucked behind an inner staircase);
                # connect it cleanly to its best adjacent indoor space and record `via` so connects_to is accurate.
                nbr_rank = {"staircase": 0, "dressing": 1, "living_room": 2, "dining": 3,
                            "kitchen": 4, "study": 5, "bedroom": 6, "master_bedroom": 7, "store": 8}
                nbr_hits = []
                for o in fl_items:
                    if o is r or o.get("is_exterior") or o["type"] not in nbr_rank:
                        continue
                    for ou0, ou1, ov0, ov1 in _room_local_rects(o):
                        if abs(u0 - ou1) < 0.02 and min(v1, ov1) - max(v0, ov0) >= 0.65:
                            nbr_hits.append((nbr_rank[o["type"]], -(min(v1, ov1) - max(v0, ov0)), "left", max(v0, ov0), min(v1, ov1), o["type"]))
                        if abs(u1 - ou0) < 0.02 and min(v1, ov1) - max(v0, ov0) >= 0.65:
                            nbr_hits.append((nbr_rank[o["type"]], -(min(v1, ov1) - max(v0, ov0)), "right", max(v0, ov0), min(v1, ov1), o["type"]))
                        if abs(v0 - ov1) < 0.02 and min(u1, ou1) - max(u0, ou0) >= 0.65:
                            nbr_hits.append((nbr_rank[o["type"]], -(min(u1, ou1) - max(u0, ou0)), "front", max(u0, ou0), min(u1, ou1), o["type"]))
                        if abs(v1 - ov0) < 0.02 and min(u1, ou1) - max(u0, ou0) >= 0.65:
                            nbr_hits.append((nbr_rank[o["type"]], -(min(u1, ou1) - max(u0, ou0)), "back", max(u0, ou0), min(u1, ou1), o["type"]))
                if nbr_hits:
                    nbr_hits.sort()
                    _, _, side, lo, hi, ntype = nbr_hits[0]
                    r["corridor_side"] = side
                    r["via"] = ntype
                    if side in ("left", "right"):
                        r["door_v_min"], r["door_v_max"] = lo, hi
                        r.pop("door_u_min", None)
                        r.pop("door_u_max", None)
                    else:
                        r["door_u_min"], r["door_u_max"] = lo, hi
                        r.pop("door_v_min", None)
                        r.pop("door_v_max", None)
    return local


def add_walls(design, inp):
    """Wall pieces per floor: thick where nothing indoor is on the other side, thin between rooms.
    Handles L-shaped sub-rectangles accurately and keeps corridor-to-corridor junctions open."""
    k = FT_TO_M if inp["unit"] == "ft" else 1.0
    outer, inner = (round(t / k, 3) for t in WALL_M[inp["weather"]])
    indoor = [r for r in design["rooms"] if not r.get("is_exterior") and r["type"] not in ("balcony", "garden", "garage")]
    boxes = []
    for r in indoor:
        sub_rects = r.get("rects") or [{"x": r["x"], "y": r["y"], "width": r["width"], "height": r["height"]}]
        for sr in sub_rects:
            boxes.append({
                "owner": r["id"], "type": r["type"], "floor": r["floor"],
                "x": sr["x"], "y": sr["y"], "width": sr["width"], "height": sr["height"],
                "room": r,
            })

    walls = {}
    room_totals = {}
    for bx in boxes:
        r = bx["room"]
        x0, y0, x1, y1 = bx["x"], bx["y"], bx["x"] + bx["width"], bx["y"] + bx["height"]
        total = {}
        for side, fixed, lo, hi, axis in (("left", x0, y0, y1, "x"), ("right", x1, y0, y1, "x"),
                                          ("bottom", y0, x0, x1, "y"), ("top", y1, x0, x1, "y")):
            along, size, across = ("y", "height", "width") if axis == "x" else ("x", "width", "height")
            others = [o for o in boxes if o is not bx and o["floor"] == bx["floor"]
                      and abs((o[axis] + (o[across] if side in ("left", "bottom") else 0)) - fixed) < 0.03]
            cuts = sorted({lo, hi} | {c for o in others for c in (o[along], o[along] + o[size]) if lo < c < hi})
            shared = 0.0
            for a, b in zip(cuts, cuts[1:]):
                if b - a < 1e-4:
                    continue
                touching = [o for o in others if o[along] - 0.03 <= a and b <= o[along] + o[size] + 0.03]
                is_inner = bool(touching)
                shared += (b - a) if is_inner else 0
                if any(o["owner"] == bx["owner"] for o in touching):
                    continue
                if bx["type"] == "corridor" and any(o["type"] == "corridor" for o in touching):
                    continue
                seg = (fixed, a, fixed, b) if axis == "x" else (a, fixed, b, fixed)
                key = (bx["floor"],) + tuple(round(v, 2) for v in seg)
                walls[key] = {"floor": bx["floor"], "x1": seg[0], "y1": seg[1], "x2": seg[2], "y2": seg[3],
                              "thickness": inner if is_inner else outer, "outer": not is_inner}
            total[side] = inner / 2 if shared > (hi - lo) / 2 else outer
        if r["id"] not in room_totals:
            room_totals[r["id"]] = total
    for r in indoor:
        tot = room_totals.get(r["id"], {"left": outer, "right": outer, "bottom": outer, "top": outer})
        r["clear_width"] = round(max(0, r["width"] - tot["left"] - tot["right"]), 2)
        r["clear_height"] = round(max(0, r["height"] - tot["bottom"] - tot["top"]), 2)
    design["walls"] = list(walls.values())


def build_design(inp, box, U, V, local, tight, trim_mode="both"):
    """Turn one local layout into output rooms, pillars, warnings and summary."""
    unit = inp["unit"]
    k = FT_TO_M if unit == "ft" else 1.0
    ns = inp["facing"] in ("north", "south")

    def q(metres):
        return round(metres / k, 3)

    merge_extra_stores(local, inp, U, V)
    trim_corridors(local, inp, U, V, trim_mode=trim_mode)
    align_corridor_doors(local)
    pillars_local = tidy_pillars(compute_pillars_local(local, U, V, inp["floors"]), local, U, V)
    if any(r.get("open") for r in local):
        connect_rooms(local, U, V, pillars_local)
    _resolve_suite_doors(local, pillars_local)

    rooms, counts, small, stair_warnings = [], {}, [], []
    unfit_stairs = 0
    local.sort(key=lambda r: (r["floor"], r["v0"], r["u0"]))
    for n, r in enumerate(local, 1):
        t = r["type"]
        counts[t] = counts.get(t, 0) + 1
        lrects = _room_local_rects(r)
        wrects = []
        for lu0, lu1, lv0, lv1 in lrects:
            wa = to_world(inp["facing"], box, lu0, lv0)
            wb = to_world(inp["facing"], box, lu1, lv1)
            wx0, wx1 = sorted((q(wa[0]), q(wb[0])))
            wy0, wy1 = sorted((q(wa[1]), q(wb[1])))
            wrects.append((wx0, wy0, wx1, wy1))
        x0 = min(wr[0] for wr in wrects)
        y0 = min(wr[1] for wr in wrects)
        x1 = max(wr[2] for wr in wrects)
        y1 = max(wr[3] for wr in wrects)
        if t == "staircase":
            label = stair_label(r)
        elif t == "garage":
            n_cars = int(r.get("cars") or inp.get("cars_to_park") or 1)
            label = f"Parking ({n_cars} Car{'s' if n_cars != 1 else ''})"
        else:
            label = ROOMS[t][0]
            if t not in ("master_bedroom", "garden"):
                if t not in ("corridor", "dining", "study", "balcony") or sum(1 for x in local if x["type"] == t) > 1:
                    label += f" {counts[t]}"
        if t == "bathroom":
            label = f"{'Attached' if r.get('ensuite') else 'Common'} Bath {counts[t]}"
        room = {"id": f"R{n:02d}", "type": t, "label": label, "floor": r["floor"],
                "x": x0, "y": y0, "width": round(x1 - x0, 3), "height": round(y1 - y0, 3),
                "doors": [], "windows": []}
        if t == "garage":
            room["cars"] = int(r.get("cars") or inp.get("cars_to_park") or 1)
        if len(wrects) > 1:
            poly_pts, poly_area = orthogonal_union_polygon(wrects)
            room["area"] = round(poly_area, 2)
            room["rects"] = [{"x": wr[0], "y": wr[1], "width": round(wr[2] - wr[0], 3), "height": round(wr[3] - wr[1], 3)}
                             for wr in wrects]
            room["polygon"] = [[round(px, 3), round(py, 3)] for px, py in poly_pts]
            big = max(wrects, key=lambda wr: (wr[2] - wr[0]) * (wr[3] - wr[1]))
            room["label_point"] = [round((big[0] + big[2]) / 2.0, 3), round((big[1] + big[3]) / 2.0, 3)]
        else:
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
            p_loc, s_loc = p, s
            p, s = to_world(inp["facing"], box, *p_loc), to_world(inp["facing"], box, *s_loc)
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
            if len(wrects) > 1:
                mid_u = (p_loc[0] + s_loc[0]) / 2.0
                mid_v = (p_loc[1] + s_loc[1]) / 2.0
                own_wr = wrects[0]
                for lu0, lu1, lv0, lv1 in lrects:
                    if lu0 - 1e-3 <= mid_u <= lu1 + 1e-3 and lv0 - 1e-3 <= mid_v <= lv1 + 1e-3:
                        wa = to_world(inp["facing"], box, lu0, lv0)
                        wb = to_world(inp["facing"], box, lu1, lv1)
                        own_wr = (min(q(wa[0]), q(wb[0])), min(q(wa[1]), q(wb[1])),
                                  max(q(wa[0]), q(wb[0])), max(q(wa[1]), q(wb[1])))
                        break
                if horizontal:
                    nx_, ny_ = (0, 1) if abs(fixed - own_wr[1]) <= abs(fixed - own_wr[3]) else (0, -1)
                    item.update(x1=start, y1=fixed, x2=end, y2=fixed, nx=nx_, ny=ny_)
                else:
                    nx_, ny_ = (1, 0) if abs(fixed - own_wr[0]) <= abs(fixed - own_wr[2]) else (-1, 0)
                    item.update(x1=fixed, y1=start, x2=fixed, y2=end, nx=nx_, ny=ny_)
            if kind == "door":
                if r.get("is_exterior"):
                    item["connects_to"] = r.get("to", "exterior") if is_extra else "exterior"
                elif t in ("corridor", "garage") or (t == "garden" and outside) or ("hall" in r and wall == {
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
            need = {"garage": (1.9, 2.2), "garden": (1.4, 2.0), "bathroom": (BATH_MIN_WIDTH_M, BATH_MIN_LENGTH_M),
                    "dressing": (0.9, 1.0), "store": (1.0, 1.4), "balcony": (1.0, 2.0),
                    "corridor": (CORRIDOR_MIN_WIDTH_M, CORRIDOR_MIN_LENGTH_M)}.get(t, (2.1, 2.4))
            if short < need[0] - 0.01 or long_ < need[1] - 0.01:
                small.append(label)
        rooms.append(room)

    col_short_m, col_long_m = column_section_m(inp["floors"])
    pillars = []
    for idx, p in enumerate(pillars_local, 1):
        wx, wy = to_world(inp["facing"], box, p["u"], p["v"])
        du_m, dv_m = p.get("du", col_short_m), p.get("dv", col_long_m)
        w_m, h_m = (du_m, dv_m) if ns else (dv_m, du_m)
        pillars.append({
            "id": f"P{idx:02d}", "x": q(wx), "y": q(wy),
            "width": q(w_m), "height": q(h_m), "size": q(max(w_m, h_m)),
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
    tight_sides = [s for s in ("front", "rear", "left", "right") if inp[f"setback_{s}"] * k < TIGHT_SETBACK_M - 1e-6]
    if tight_sides:
        warnings.append(
            f"Boundary footings: {', '.join(tight_sides)} setback(s) are under {q(TIGHT_SETBACK_M):g} {unit}; "
            "perimeter columns are inset flush with walls and will require eccentric or strap-beam footings."
        )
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
                                         "floors", "wall_height", "corridor_preference", "cars_to_park",
                                         "stair_main_location", "stair_terrace_location", "stair_width", "stair_shape")}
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
    notes.append(STRUCTURAL_DISCLAIMER)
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
    bare = [str(f) for f in range(1, inp["floors"] + 1)
            if not any(r["type"] == "bathroom" and r["floor"] == f for r in rooms)]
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
        pillar_size=q(col_long_m),
        pillar_width=q(col_short_m),
        pillar_depth=q(col_long_m),
        structural_disclaimer=STRUCTURAL_DISCLAIMER)

    dark = sum(not r["windows"] for r in living)
    pairs = [(a, b) for a in rooms for b in rooms
             if a["type"] == "kitchen" and b["type"] == "dining" and a["floor"] == b["floor"]]
    near = not pairs or any(math.dist((a["x"] + a["width"] / 2, a["y"] + a["height"] / 2),
                                      (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)) * k <= 4 for a, b in pairs)
    ref_bed_area = _ref_bedroom_area_local(local)
    ratio_pen = 0.0
    for r_loc in local:
        t_loc = r_loc["type"]
        if t_loc not in ROOM_BED_RATIO:
            continue
        if t_loc == "living_room" and _is_standalone_hall_floor(local, r_loc["floor"]):
            continue
        r_area = (r_loc["u1"] - r_loc["u0"]) * (r_loc["v1"] - r_loc["v0"])
        ratio_val = r_area / max(ref_bed_area, 1.0)
        lo_r, hi_r = ROOM_BED_RATIO[t_loc]
        if ratio_val > hi_r + 0.05:
            ratio_pen += min(6.0, 4.0 * (ratio_val - hi_r))
        elif ratio_val < lo_r - 0.05:
            ratio_pen += min(4.0, 4.0 * (lo_r - ratio_val))
    bed_rooms = [r for r in rooms if r["type"] in ("bedroom", "master_bedroom")]
    bed_ars = []
    for br in bed_rooms:
        if br.get("rects"):
            big_r = max(br["rects"], key=lambda sr: sr["width"] * sr["height"])
            bw_, bh_ = big_r["width"], big_r["height"]
        else:
            bw_, bh_ = br["width"], br["height"]
        bed_ars.append(max(bw_, bh_) / max(min(bw_, bh_), 0.01))
    bed_sq_pen = (
        22.0 * sum(max(0.0, ar - 1.12) for ar in bed_ars) / max(len(bed_ars), 1)
        + 8.0 * max((max(0.0, ar - 1.30) for ar in bed_ars), default=0.0)
    )
    corr_shape_pen = 0.0
    full_span_pen = 0.0
    for c_loc in (r for r in local if r["type"] == "corridor"):
        c_short, c_long = sorted((c_loc["u1"] - c_loc["u0"], c_loc["v1"] - c_loc["v0"]))
        if c_short > CORRIDOR_MAX_WIDTH_M + 0.01 or c_long / max(c_short, 0.01) < CORRIDOR_MIN_ASPECT:
            corr_shape_pen += 25.0
        if c_loc.get("is_spine") and c_loc["v0"] < 0.05 and c_loc["v1"] > V - 0.05:
            full_span_pen += 1.5
    score = (100 - 10 * facing - 8 * through - 40 * bool(unreachable) - 25 * tight - 12 * unfit_stairs
             - 4 * len(small) - 6 * dark - ratio_pen - bed_sq_pen - corr_shape_pen - full_span_pen
             - 8 * sum(max(0, s - 1.6) for s in shapes) / max(len(shapes), 1)
             - 0.4 * max(0, summary["circulation_pct"] - 10) - (0 if near else 6)
             - 8 * sum(w.startswith("Vastu") for w in warnings)
             - 30 * sum(r["area"] for r in rooms if r["type"] == "staircase") / max(floor_area, 0.01)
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
    """All distinct designs, best first. Honors per-floor corridor counts strictly and
    explores trimmed / partial / front-living corridor patterns alongside classic layouts."""
    box = envelope(inp)
    ns = inp["facing"] in ("north", "south")
    U = box[2] - box[0] if ns else box[3] - box[1]
    V = box[3] - box[1] if ns else box[2] - box[0]
    corr = min(1.2, max(0.9, U * 0.12), U * 0.28)
    fc1 = inp["floor_configs"][0]
    cars_n = fc1["parking_spaces"]
    est_gar_w = (min(U - 2.6, max(2.0, (CAR_AREA_M2 * cars_n) / 3.2)) if cars_n > 0 else 0.0)
    f1_non_front = (fc1["bedrooms"] + fc1["bathrooms"] + fc1["kitchens"] + fc1["dining_rooms"]
                    + fc1["balconies"] + fc1["study_rooms"] + fc1["store_rooms"] + max(0, fc1["living_rooms"] - 1))
    any_corr = any(fc.get("corridors", 0) > 0 for fc in inp["floor_configs"])
    has_branch = any(fc.get("corridors", 0) >= 2 for fc in inp["floor_configs"])
    all_open = not any_corr

    plans = []
    if any_corr:
        for ratio in (0.5, 0.42, 0.58, 0.36, 0.64):
            if (U - corr) * min(ratio, 1 - ratio) >= 2.0:
                base_name = "Trimmed central corridor" if ratio == 0.5 else "Wide and narrow wings"
                plans.append((base_name, "central", ratio, False, "both", 1))
                plans.append(("Day and night wings", "central", ratio, True, "both", 0))
        if (U - corr) * 0.5 >= 2.0:
            plans.append(("Central corridor", "central", 0.5, False, "rear", 0 if has_branch else 1))
        if fc1["living_rooms"] >= 1 and f1_non_front >= 1 and U - est_gar_w >= 3.2 and V >= 7.5:
            for ratio in (0.5, 0.44):
                if (U - corr) * min(ratio, 1 - ratio) >= 2.0 or fc1.get("corridors", 0) == 0:
                    plans.append(("Front living room & corridor", "hall", ratio, False, "both", 1))
        if U - corr <= 8.5 or not plans:
            plans.append(("Side corridor", "side", 0.5, False, "both", 0))
            plans.append(("Side corridor (front entry)", "side", 0.5, False, "rear", 0))
    else:
        plans += [(name, "open", ratio, zoned, "full", 0) for name, ratio, zoned in (
            ("No corridor, equal halves", 0.5, False), ("No corridor, wide and narrow", 0.58, False),
            ("No corridor, day and night", 0.45, True), ("No corridor, narrow and wide", 0.42, False),
            ("No corridor, uneven halves", 0.64, False), ("No corridor, wide living side", 0.36, True))]
        if fc1["living_rooms"] >= 1 and f1_non_front >= 1 and U - est_gar_w >= 3.2 and V >= 7:
            plans.append(("No corridor, front living room", "openhall", 0.5, False, "full", 0))

    pool, flags = [], (False, True)
    for name, plan, ratio, zoned, trim_mode, bside in plans:
        for mirror in flags:
            for a in flags:
                for b in flags:
                    for last in flags:
                        local, tight = layout_local(
                            inp, U, V, mirror, a, b, plan, ratio, zoned, all_attached, last, branch_side=bside
                        )
                        if plan.endswith("hall") and any(r["v1"] <= r["v0"] for r in local):
                            continue
                        for cand_local in filter(None, (local, stair_to_front(local))):
                            design = build_design(inp, box, U, V, copy.deepcopy(cand_local), tight, trim_mode=trim_mode)
                            design["name"] = name
                            sig = {(r["floor"], r["type"], r["col"], round(r["v0"] / (1.0 if r["col"] is not None else 9)))
                                   for r in cand_local if r["type"] not in ("corridor", "staircase")}
                            design["sig"] = (f"{plan}:{trim_mode}:{bside}", sig)
                            design["open"] = all_open
                            pool.append(design)

    chosen = []
    if all_open:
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
    if any(fc["bedrooms"] >= 1 and fc["bathrooms"] == fc["bedrooms"] for fc in inp["floor_configs"]):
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
    for design in options:
        add_walls(design, inp)
    result = {"input": inp, "options": options, "has_more": offset + len(options) < len(designs)}
    if options:
        result.update(walls=options[0]["walls"], summary=options[0]["summary"], rooms=options[0]["rooms"], pillars=options[0]["pillars"])
    return result


# ---------------------------------------------------------------- validation
def validate_layout(data):
    """Compare the rooms and pillars with the inputs. An empty list means they match."""
    inp = read_inputs(data.get("input") or data)
    rooms = data.get("rooms") or []
    problems = []

    def count(*types, floor=None):
        return sum(r.get("type") in types and (floor is None or r.get("floor", 1) == floor) for r in rooms)

    for name, got, want in (
        ("bedrooms", count("bedroom", "master_bedroom"), inp["bedrooms"]),
        ("bathrooms", count("bathroom"), inp["bathrooms"]),
        ("living rooms", count("living_room"), inp["living_rooms"]),
        ("kitchens", count("kitchen"), inp["kitchens"]),
        ("parking bays", count("garage"), 1 if inp["parking_spaces"] > 0 else 0),
        ("dining rooms", count("dining"), inp["dining_rooms"]),
        ("balconies", count("balcony"), inp["balconies"]),
        ("study rooms", count("study"), inp["study_rooms"]),
        ("gardens", count("garden"), int(inp["has_garden"])),
        ("floors", len({r.get("floor", 1) for r in rooms}), inp["floors"]),
    ):
        if got != want:
            problems.append(f"{name}: asked for {want}, layout has {got}")
    if count("store") < inp["store_rooms"]:
        problems.append(f"store rooms: asked for at least {inp['store_rooms']}, layout has {count('store')}")

    for fc in inp["floor_configs"]:
        fl = fc["floor"]
        for name, got, want in (
            ("bedrooms", count("bedroom", "master_bedroom", floor=fl), fc["bedrooms"]),
            ("bathrooms", count("bathroom", floor=fl), fc["bathrooms"]),
            ("living rooms", count("living_room", floor=fl), fc["living_rooms"]),
            ("kitchens", count("kitchen", floor=fl), fc["kitchens"]),
            ("dining rooms", count("dining", floor=fl), fc["dining_rooms"]),
            ("balconies", count("balcony", floor=fl), fc["balconies"]),
            ("study rooms", count("study", floor=fl), fc["study_rooms"]),
            ("parking bays", count("garage", floor=fl), 1 if fc["parking_spaces"] > 0 else 0),
        ):
            if got != want:
                problems.append(f"floor {fl} {name}: asked for {want}, layout has {got}")
        if count("store", floor=fl) < fc["store_rooms"]:
            problems.append(f"floor {fl} store rooms: asked for at least {fc['store_rooms']}, layout has {count('store', floor=fl)}")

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

    for fc in inp["floor_configs"]:
        fl = fc["floor"]
        want_c = fc.get("corridors", 0)
        got_c = count("corridor", floor=fl)
        if got_c != want_c:
            problems.append(f"floor {fl} corridors: asked for {want_c}, layout has {got_c}")
    k_chk = FT_TO_M if inp["unit"] == "ft" else 1.0
    for c in rooms:
        if c.get("type") == "corridor":
            cs, cl = sorted((c["width"] * k_chk, c["height"] * k_chk))
            if cs > CORRIDOR_MAX_WIDTH_M + 0.05:
                problems.append(f"{c.get('id', 'corridor')} is too wide ({cs:.2f} m) to be a corridor")
            if cl / max(cs, 0.01) < CORRIDOR_MIN_ASPECT - 0.05:
                problems.append(f"{c.get('id', 'corridor')} is too squarish ({cs:.2f} × {cl:.2f} m)")
    if inp["parking_spaces"] > 0:
        got_cars = sum(int(r.get("cars", 1)) for r in rooms if r.get("type") == "garage")
        if got_cars != inp["parking_spaces"]:
            problems.append(f"cars to park: asked for {inp['parking_spaces']}, layout fits {got_cars}")

    eps = 0.02
    for i, a in enumerate(rooms):
        a_rects = a.get("rects") or [a]
        for ar in a_rects:
            if (ar["x"] < -eps or ar["y"] < -eps or ar["x"] + ar["width"] > inp["plot_width"] + eps
                    or ar["y"] + ar["height"] > inp["plot_length"] + eps):
                problems.append(f"{a.get('id')} is outside the plot")
                break
        for b in rooms[i + 1:]:
            if a.get("floor", 1) != b.get("floor", 1):
                continue
            b_rects = b.get("rects") or [b]
            overlapped = any(
                min(ar["x"] + ar["width"], br["x"] + br["width"]) - max(ar["x"], br["x"]) > eps
                and min(ar["y"] + ar["height"], br["y"] + br["height"]) - max(ar["y"], br["y"]) > eps
                for ar in a_rects for br in b_rects
            )
            if overlapped:
                problems.append(f"{a.get('id')} overlaps {b.get('id')}")
    try:
        k_val = FT_TO_M if inp["unit"] == "ft" else 1.0
        bx0, by0, bx1, by1 = (c / k_val for c in envelope(inp))
        corners = ((bx0, by0), (bx0, by1), (bx1, by0), (bx1, by1))
        for fl in range(1, inp["floors"] + 1):
            fl_rooms = [r for r in rooms if r.get("floor", 1) == fl]
            fl_bals = [r for r in fl_rooms if r.get("type") == "balcony"]
            if not fl_bals:
                continue
            blocked_corners = sum(
                any(r.get("type") in ("staircase", "garage", "garden")
                    and r["x"] - eps <= cx <= r["x"] + r["width"] + eps
                    and r["y"] - eps <= cy <= r["y"] + r["height"] + eps
                    for r in fl_rooms)
                for cx, cy in corners
            )
            at_vertex = 0
            for b in fl_bals:
                on_x = abs(b["x"] - bx0) <= eps or abs(b["x"] + b["width"] - bx1) <= eps
                on_y = abs(b["y"] - by0) <= eps or abs(b["y"] + b["height"] - by1) <= eps
                if on_x and on_y:
                    at_vertex += 1
                elif not (on_x or on_y):
                    problems.append(f"{b.get('id', 'balcony')} is not on an outer wall")
            min_vertices = 1 if len(fl_bals) == 1 else min(len(fl_bals), max(1, 4 - blocked_corners))
            if at_vertex < min_vertices:
                problems.append(f"floor {fl}: expected at least {min_vertices} balcony at a house vertex, got {at_vertex}")
    except ValueError:
        pass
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
    if "x1" in o and "y1" in o and "x2" in o and "y2" in o:
        return ((o["x1"], o["y1"]), (o["x2"], o["y2"]), (o.get("nx", 0), o.get("ny", 1)))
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
        elif r["type"] == "garden":
            if r.get("polygon"):
                pts_g = " ".join(f"{pt(px, py)[0]:.1f},{pt(px, py)[1]:.1f}" for px, py in r["polygon"])
                s.append(f'<polygon points="{pts_g}" fill="{ROOMS["garden"][1]}" stroke="#4d7c0f" stroke-width="1.8" stroke-dasharray="5,3"/>')
            else:
                s.append(rect(r["x"], r["y"], r["width"], r["height"],
                              ROOMS["garden"][1], "#4d7c0f", 1.8, "5,3"))
        else:
            fill = ROOMS.get(r["type"], ("", "#f1f5f9"))[1]
            if r.get("polygon"):
                s.append(poly_svg(r["polygon"], fill, "#1e293b", 2))
            else:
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

    corr_rooms = [r for r in rooms if r["type"] == "corridor"]
    for i, a in enumerate(corr_rooms):
        for b in corr_rooms[i + 1:]:
            ov_x0, ov_x1 = max(a["x"], b["x"]), min(a["x"] + a["width"], b["x"] + b["width"])
            ov_y0, ov_y1 = max(a["y"], b["y"]), min(a["y"] + a["height"], b["y"] + b["height"])
            if abs(ov_x0 - ov_x1) < 0.03 and ov_y1 - ov_y0 > 0.3:
                s.append(line(pt(ov_x0, ov_y0 + 0.04), pt(ov_x0, ov_y1 - 0.04), ROOMS["corridor"][1], 3.5))
            elif abs(ov_y0 - ov_y1) < 0.03 and ov_x1 - ov_x0 > 0.3:
                s.append(line(pt(ov_x0 + 0.04, ov_y0), pt(ov_x1 - 0.04, ov_y0), ROOMS["corridor"][1], 3.5))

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
        lp = r.get("label_point")
        cx, cy = pt(lp[0], lp[1]) if lp else pt(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
        if r.get("rects"):
            big_r = max(r["rects"], key=lambda sr: sr["width"] * sr["height"])
            w_px, h_px = big_r["width"] * scale, big_r["height"] * scale
        else:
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

    for w in data.get("walls") or []:
        if w["floor"] == floor:
            (ax, ay), (bx, by) = pt(w["x1"], w["y1"]), pt(w["x2"], w["y2"])
            px_per = math.dist((ax, ay), (bx, by)) / max(math.dist((w["x1"], w["y1"]), (w["x2"], w["y2"])), 0.01)
            s.insert(len(s), f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="#334155" '
                             f'stroke-opacity="0.75" stroke-width="{w["thickness"] * px_per:.1f}" stroke-linecap="square"/>')

    for p in floor_pillars:
        px, py = pt(p["x"], p["y"])
        pw_px = max(5.5, float(p.get("width", p.get("size", PILLAR_SIZE_M / k))) * scale)
        ph_px = max(5.5, float(p.get("height", p.get("size", PILLAR_SIZE_M / k))) * scale)
        is_tr = p.get("kind") == "transfer"
        p_fill = "#dc2626" if is_tr else "#0f172a"
        s.append(f'<rect x="{px - pw_px / 2:.1f}" y="{py - ph_px / 2:.1f}" width="{pw_px:.1f}" height="{ph_px:.1f}" '
                 f'fill="{p_fill}" stroke="#ffffff" stroke-width="1.2"/>')
        if is_tr:
            dx, dy = pw_px / 2 - 1.2, ph_px / 2 - 1.2
            s.append(line((px - dx, py - dy), (px + dx, py + dy), "#ffffff", 1.1))
            s.append(line((px + dx, py - dy), (px - dx, py + dy), "#ffffff", 1.1))
            s.append(text(px + pw_px / 2 + 2, py - ph_px / 2 + 2, p.get("id", "P"), 8, "start", 700, halo=True))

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
    s.append(text(left, height - 14, "Conceptual RCC column layout (IS 456 / IS 1893 / IS 13920) — verify sizes, steel & footings with a licensed structural engineer.", 9.5))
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
        is_garden = (r["type"] == "garden")
        face = EXTERIOR_STAIR_FILL if is_ext_stair else ROOMS.get(r["type"], ("", "#f1f5f9"))[1]
        edge = "#4d7c0f" if is_garden else "#1e293b"
        ls = "--" if (is_ext_stair or is_garden) else "-"
        if r.get("polygon"):
            ax.add_patch(Polygon(r["polygon"], closed=True, facecolor=face, edgecolor=edge, linestyle=ls))
        else:
            ax.add_patch(Rectangle((r["x"], r["y"]), r["width"], r["height"],
                                   facecolor=face, edgecolor=edge, linestyle=ls))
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
        lp = r.get("label_point") or [r["x"] + r["width"] / 2, r["y"] + r["height"] / 2]
        ax.text(lp[0], lp[1], label,
                ha="center", va="center", fontsize=6.5,
                bbox=dict(boxstyle="round,pad=0.12", facecolor="white", alpha=0.65, edgecolor="none")
                if r["type"] == "staircase" else None)
    fl_corrs = [r for r in data["rooms"] if r["floor"] == floor and r["type"] == "corridor"]
    for i, a in enumerate(fl_corrs):
        for b in fl_corrs[i + 1:]:
            ov_x0, ov_x1 = max(a["x"], b["x"]), min(a["x"] + a["width"], b["x"] + b["width"])
            ov_y0, ov_y1 = max(a["y"], b["y"]), min(a["y"] + a["height"], b["y"] + b["height"])
            if abs(ov_x0 - ov_x1) < 0.03 and ov_y1 - ov_y0 > 0.3:
                ax.plot([ov_x0, ov_x0], [ov_y0 + 0.04, ov_y1 - 0.04], color=ROOMS["corridor"][1], lw=3.0, zorder=4)
            elif abs(ov_y0 - ov_y1) < 0.03 and ov_x1 - ov_x0 > 0.3:
                ax.plot([ov_x0 + 0.04, ov_x1 - 0.04], [ov_y0, ov_y0], color=ROOMS["corridor"][1], lw=3.0, zorder=4)

    for p in (p for p in (data.get("pillars") or []) if floor in (p.get("floors") or [1])):
        pw_u = float(p.get("width", p.get("size", 0.3)))
        ph_u = float(p.get("height", p.get("size", 0.3)))
        is_tr = p.get("kind") == "transfer"
        color = "#dc2626" if is_tr else "#0f172a"
        ax.add_patch(Rectangle((p["x"] - pw_u / 2, p["y"] - ph_u / 2), pw_u, ph_u,
                               facecolor=color, edgecolor="#ffffff", linewidth=0.8, zorder=6))
        if is_tr:
            dx, dy = pw_u * 0.38, ph_u * 0.38
            ax.plot([p["x"] - dx, p["x"] + dx], [p["y"] - dy, p["y"] + dy], color="#ffffff", lw=0.8, zorder=7)
            ax.plot([p["x"] + dx, p["x"] - dx], [p["y"] - dy, p["y"] + dy], color="#ffffff", lw=0.8, zorder=7)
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
