#!/usr/bin/env python3
import json
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
BACKEND_OUTPUT = BASE_DIR / "output.json"
FRONTEND_OUTPUT = FRONTEND_DIR / "output.json"
HOST = "127.0.0.1"
PORT = 8002

DEFAULT_INPUT = {
    "plot_width": 12.0,
    "plot_length": 15.0,
    "unit": "m",
    "terrain": "flat",
    "slope_angle_deg": 0.0,
    "weather": "hot",
    "facing": "north",
    "location": "Hyderabad, India",
    "bedrooms": 3,
    "bathrooms": 2,
    "floors": 1,
    "living_rooms": 1,
    "kitchens": 1,
    "dining_room": True,
    "parking_spaces": 1,
    "has_balcony": True,
    "study_room": False,
    "vastu_preference": False,
    "architectural_style": "modern",
    "setback_front": 1.5,
    "setback_rear": 1.0,
    "setback_left": 1.0,
    "setback_right": 1.0,
    "wall_height": 3.0,
    "user_notes": "",
}


def generate_design(raw_payload):
    payload = raw_payload if isinstance(raw_payload, dict) else {}
    unit = payload.get("unit", "m")
    if unit not in ("m", "ft"):
        unit = "m"
    scale = 1.0 if unit == "m" else 3.28084

    def to_num(val, default, min_val=0.0):
        try:
            v = float(val)
        except (TypeError, ValueError):
            v = float(default)
        return max(min_val, v)

    def to_int(val, default, min_val=0, max_val=20):
        try:
            v = int(float(val))
        except (TypeError, ValueError):
            v = int(default)
        return max(min_val, min(max_val, v))

    def to_bool(val, default=False):
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        if val is None:
            return default
        return bool(val)

    plot_width = round(to_num(payload.get("plot_width"), 12.0 * scale, 3.0 * scale), 2)
    plot_length = round(to_num(payload.get("plot_length"), 15.0 * scale, 3.0 * scale), 2)
    terrain = payload.get("terrain", "flat")
    if terrain not in ("flat", "sloped"):
        terrain = "flat"
    weather = payload.get("weather", "hot")
    if weather not in ("hot", "humid", "cold", "rainy"):
        weather = "hot"
    facing = payload.get("facing", "north")
    if facing not in ("north", "south", "east", "west"):
        facing = "north"
    style = payload.get("architectural_style", "modern")
    if style not in ("modern", "traditional", "minimalist", "tropical"):
        style = "modern"

    bedrooms = to_int(payload.get("bedrooms"), 3, 1, 12)
    bathrooms = to_int(payload.get("bathrooms"), 2, 1, 10)
    floors = to_int(payload.get("floors"), 1, 1, 5)
    living_rooms = to_int(payload.get("living_rooms"), 1, 1, 4)
    kitchens = to_int(payload.get("kitchens"), 1, 1, 3)
    dining_room = to_bool(payload.get("dining_room"), True)
    parking_spaces = to_int(payload.get("parking_spaces"), 1, 0, 4)
    has_balcony = to_bool(payload.get("has_balcony"), True)
    study_room = to_bool(payload.get("study_room"), False)
    vastu_preference = to_bool(payload.get("vastu_preference"), False)

    slope_angle_deg = to_num(
        payload.get("slope_angle_deg"), 10.0 if terrain == "sloped" else 0.0, 0.0
    )
    slope_angle_deg = round(min(45.0, slope_angle_deg), 1) if terrain == "sloped" else 0.0
    wall_height = round(to_num(payload.get("wall_height"), 3.0 * scale, 2.4 * scale), 2)
    location = str(payload.get("location") or "").strip()[:120]
    user_notes = str(payload.get("user_notes") or "").strip()[:1000]

    sb_front = round(to_num(payload.get("setback_front"), 1.5 * scale, 0.0), 2)
    sb_rear = round(to_num(payload.get("setback_rear"), 1.0 * scale, 0.0), 2)
    sb_left = round(to_num(payload.get("setback_left"), 1.0 * scale, 0.0), 2)
    sb_right = round(to_num(payload.get("setback_right"), 1.0 * scale, 0.0), 2)

    warnings = []
    if sb_left + sb_right >= plot_width - 2.5 * scale:
        max_lr = round(max(0.0, (plot_width - 3.0 * scale) / 2.0), 2)
        sb_left = min(sb_left, max_lr)
        sb_right = min(sb_right, max_lr)
        warnings.append("Left/right setbacks clamped to preserve buildable width.")
    if sb_front + sb_rear >= plot_length - 2.5 * scale:
        max_fb = round(max(0.0, (plot_length - 3.0 * scale) / 2.0), 2)
        sb_front = min(sb_front, max_fb)
        sb_rear = min(sb_rear, max_fb)
        warnings.append("Front/rear setbacks clamped to preserve buildable length.")

    bx, by = sb_left, sb_front
    bw = round(plot_width - sb_left - sb_right, 2)
    bh = round(plot_length - sb_front - sb_rear, 2)

    if weather == "rainy":
        roof_type = "Pitched Gable Roof (30 deg slope)"
        overhang = round(0.9 * scale, 2)
        climate_notes = [
            "Steep roof pitch with wide eaves for heavy monsoon drainage.",
            "Raised damp-proof plinth recommended to prevent seepage.",
            "Deep window chajjas/overhangs protect openings from driving rain.",
        ]
    elif weather == "humid":
        roof_type = "Ventilated Sloped Roof"
        overhang = round(0.75 * scale, 2)
        climate_notes = [
            "Cross-ventilation prioritized via opposing exterior windows.",
            "Higher ceiling clearance improves stack-effect airflow.",
            "Shaded exterior overhangs cut glare while keeping windows open.",
        ]
    elif weather == "cold":
        roof_type = "Insulated Steep Roof (Thermal Retention)"
        overhang = round(0.35 * scale, 2)
        climate_notes = [
            "Compact envelope and insulated double-glazed windows limit heat loss.",
            "Smaller shaded openings; larger glazing oriented toward the sun.",
            "Thermal mass flooring recommended for passive daytime heat storage.",
        ]
    else:
        roof_type = "Flat Cool Roof with Parapet & Heat Insulation"
        overhang = round(0.8 * scale, 2)
        climate_notes = [
            "High-albedo cool roof coating and recessed shading cut solar gain.",
            "Night-flush cross-ventilation windows aligned with prevailing breeze.",
            "Utility buffers (bathrooms/stairs) reduce direct solar heat inside bedrooms.",
        ]

    if terrain == "sloped":
        foundation_type = f"Stepped Plinth & Retaining Wall ({slope_angle_deg} deg slope)"
        climate_notes.append("Foundation stepped along terrain contour with perimeter drainage.")
    else:
        foundation_type = "Reinforced Concrete Slab-on-Grade"

    if vastu_preference:
        climate_notes.append(
            "Vastu preference noted: target SE kitchen and SW master bedroom in solver tuning."
        )

    weights = {
        "living_room": 1.6,
        "master_bedroom": 1.45,
        "bedroom": 1.2,
        "garage": 1.35,
        "kitchen": 1.0,
        "dining": 1.0,
        "study": 0.9,
        "staircase": 0.65,
        "bathroom": 0.6,
        "balcony": 0.85,
    }
    labels = {
        "living_room": "Living Room",
        "master_bedroom": "Master Bedroom",
        "bedroom": "Bedroom",
        "garage": "Parking / Garage",
        "kitchen": "Kitchen",
        "dining": "Dining Area",
        "study": "Study Room",
        "staircase": "Staircase",
        "bathroom": "Bathroom",
        "balcony": "Balcony",
    }

    floor_rooms = {f: [] for f in range(1, floors + 1)}
    for _ in range(living_rooms):
        floor_rooms[1].append("living_room")
    if dining_room:
        floor_rooms[1].append("dining")
    for _ in range(kitchens):
        floor_rooms[1].append("kitchen")
    if parking_spaces > 0:
        floor_rooms[1].append("garage")
    if floors > 1:
        for f in range(1, floors + 1):
            floor_rooms[f].append("staircase")

    if floors == 1:
        floor_rooms[1].append("master_bedroom")
        floor_rooms[1].extend(["bedroom"] * (bedrooms - 1))
        floor_rooms[1].extend(["bathroom"] * bathrooms)
        if study_room:
            floor_rooms[1].append("study")
        if has_balcony:
            floor_rooms[1].append("balcony")
    else:
        bed_types = ["bedroom"] * (bedrooms - 1) + ["master_bedroom"]
        f1_beds = 1 if bedrooms == 1 else min(1, bedrooms - 1)
        for _ in range(f1_beds):
            floor_rooms[1].append(bed_types.pop(0))
        for idx, btype in enumerate(bed_types):
            floor_rooms[2 + (idx % (floors - 1))].append(btype)
        floor_rooms[1].append("bathroom")
        for idx in range(bathrooms - 1):
            floor_rooms[2 + (idx % (floors - 1))].append("bathroom")
        if study_room:
            floor_rooms[floors].append("study")
        if has_balcony:
            for f in range(2, floors + 1):
                floor_rooms[f].append("balcony")

    rooms = []
    eps = 0.02
    door_w_main = round(1.0 * scale, 2)
    door_w_std = round(0.9 * scale, 2)
    door_w_bath = round(0.75 * scale, 2)
    door_h = round(2.1 * scale, 2)
    win_w_std = round((1.1 if weather == "cold" else 1.5) * scale, 2)
    win_w_bath = round(0.6 * scale, 2)
    win_h_std = round((1.1 if weather == "cold" else 1.3) * scale, 2)
    win_h_bath = round(0.5 * scale, 2)
    sill_std = round(0.9 * scale, 2)
    sill_bath = round(1.6 * scale, 2)

    type_counters = {}
    for f in range(1, floors + 1):
        items = floor_rooms[f]
        if not items:
            continue
        n = len(items)
        num_rows = 1 if n <= 2 else (2 if n <= 6 else 3)
        rows = [[] for _ in range(num_rows)]
        for idx, rtype in enumerate(items):
            rows[idx % num_rows].append(rtype)

        row_weights = [sum(weights.get(t, 1.0) for t in r) for r in rows]
        total_rw = sum(row_weights) or 1.0

        cur_y = by
        floor_rects = []
        for r_idx, row in enumerate(rows):
            rh = round((by + bh) - cur_y, 2) if r_idx == num_rows - 1 else round(bh * (row_weights[r_idx] / total_rw), 2)
            w_sum = sum(weights.get(t, 1.0) for t in row) or 1.0
            cur_x = bx
            for c_idx, rtype in enumerate(row):
                rw = round((bx + bw) - cur_x, 2) if c_idx == len(row) - 1 else round(bw * (weights.get(rtype, 1.0) / w_sum), 2)
                type_counters[rtype] = type_counters.get(rtype, 0) + 1
                code = "".join(p[0].upper() for p in rtype.split("_"))[:3]
                rid = f"F{f}-{code}-{type_counters[rtype]:02d}"
                base_label = labels.get(rtype, rtype.replace("_", " ").title())
                numbered_label = base_label if rtype in ("master_bedroom", "dining", "staircase", "study") else f"{base_label} {type_counters[rtype]}"
                floor_rects.append({
                    "id": rid,
                    "type": rtype,
                    "label": numbered_label,
                    "x": round(cur_x, 2),
                    "y": round(cur_y, 2),
                    "width": rw,
                    "height": rh,
                    "floor": f,
                    "area": round(rw * rh, 2),
                    "doors": [],
                    "windows": [],
                })
                cur_x = round(cur_x + rw, 2)
            cur_y = round(cur_y + rh, 2)

        for r in floor_rects:
            ext_walls = []
            int_walls = []
            for wall, is_ext, length in [
                ("south", abs(r["y"] - by) < eps, r["width"]),
                ("north", abs(r["y"] + r["height"] - (by + bh)) < eps, r["width"]),
                ("west", abs(r["x"] - bx) < eps, r["height"]),
                ("east", abs(r["x"] + r["width"] - (bx + bw)) < eps, r["height"]),
            ]:
                (ext_walls if is_ext else int_walls).append((wall, length))

            if r["type"] in ("living_room", "garage", "balcony") and ext_walls:
                dw, dlen = ext_walls[0]
                width_use = min(door_w_main if r["type"] == "living_room" else door_w_std, round(dlen * 0.6, 2))
                conn = "exterior"
            elif int_walls:
                dw, dlen = max(int_walls, key=lambda t: t[1])
                width_use = min(door_w_bath if r["type"] == "bathroom" else door_w_std, round(dlen * 0.6, 2))
                conn = "hallway/adjacent"
            elif ext_walls:
                dw, dlen = ext_walls[0]
                width_use = min(door_w_std, round(dlen * 0.6, 2))
                conn = "exterior"
            else:
                dw, dlen, width_use, conn = "south", r["width"], min(door_w_std, round(r["width"] * 0.5, 2)), "interior"

            r["doors"].append({
                "id": f"{r['id']}-D1",
                "wall": dw,
                "offset": round(max(0.05 * scale, (dlen - width_use) / 2.0), 2),
                "width": width_use,
                "height": door_h,
                "connects_to": conn,
            })

            if r["type"] not in ("garage", "staircase") and ext_walls:
                max_wins = 2 if (weather in ("humid", "hot") and r["type"] in ("living_room", "master_bedroom", "bedroom")) else 1
                w_count = 0
                for ww, wlen in ext_walls[:max_wins]:
                    if r["type"] == "bathroom":
                        ww_use, wh_use, sill_use = min(win_w_bath, round(wlen * 0.45, 2)), win_h_bath, sill_bath
                    else:
                        ww_use, wh_use, sill_use = min(win_w_std, round(wlen * 0.55, 2)), win_h_std, sill_std
                    if ww_use <= 0.25 * scale:
                        continue
                    w_count += 1
                    r["windows"].append({
                        "id": f"{r['id']}-W{w_count}",
                        "wall": ww,
                        "offset": round(max(0.05 * scale, (wlen - ww_use) / 2.0), 2),
                        "width": ww_use,
                        "height": wh_use,
                        "sill_height": sill_use,
                        "shading_overhang": overhang,
                    })

        rooms.extend(floor_rects)

    normalized_input = {
        "plot_width": plot_width,
        "plot_length": plot_length,
        "unit": unit,
        "terrain": terrain,
        "slope_angle_deg": slope_angle_deg,
        "weather": weather,
        "facing": facing,
        "location": location,
        "bedrooms": bedrooms,
        "bathrooms": bathrooms,
        "floors": floors,
        "living_rooms": living_rooms,
        "kitchens": kitchens,
        "dining_room": dining_room,
        "parking_spaces": parking_spaces,
        "has_balcony": has_balcony,
        "study_room": study_room,
        "vastu_preference": vastu_preference,
        "architectural_style": style,
        "setback_front": sb_front,
        "setback_rear": sb_rear,
        "setback_left": sb_left,
        "setback_right": sb_right,
        "wall_height": wall_height,
        "user_notes": user_notes,
    }

    return {
        "input": normalized_input,
        "summary": {
            "unit": unit,
            "location": location or "Unspecified",
            "architectural_style": style,
            "plot_width": plot_width,
            "plot_length": plot_length,
            "plot_area": round(plot_width * plot_length, 2),
            "buildable_width": bw,
            "buildable_length": bh,
            "buildable_area": round(bw * bh, 2),
            "total_built_area": round(sum(r["area"] for r in rooms), 2),
            "floors": floors,
            "floor_height": wall_height,
            "facing": facing,
            "terrain": terrain,
            "slope_angle_deg": slope_angle_deg,
            "weather": weather,
            "foundation_type": foundation_type,
            "roof_type": roof_type,
            "vastu_preference": vastu_preference,
            "climate_recommendations": climate_notes,
            "warnings": warnings,
        },
        "rooms": rooms,
    }


def save_output(data):
    serialized = json.dumps(data, indent=2)
    BACKEND_OUTPUT.write_text(serialized, encoding="utf-8")
    if FRONTEND_DIR.exists():
        FRONTEND_OUTPUT.write_text(serialized, encoding="utf-8")
        try:
            from plot_2d import generate_plots
            generate_plots(BACKEND_OUTPUT, FRONTEND_DIR / "plots")
        except Exception as exc:
            print(f"2D plot warning: {exc}", flush=True)


class ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, code, data):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(code)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            self._send_json(200, {"status": "ok", "service": "habitat-studio-backend", "port": PORT})
        elif path in ("/output.json", "/latest"):
            if BACKEND_OUTPUT.exists():
                self._send_json(200, json.loads(BACKEND_OUTPUT.read_text(encoding="utf-8")))
            else:
                self._send_json(404, {"error": "output.json not generated yet"})
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path != "/generate":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            payload = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": f"Invalid JSON: {exc}"})
            return
        result = generate_design(payload)
        save_output(result)
        self._send_json(200, result)


if __name__ == "__main__":
    if not BACKEND_OUTPUT.exists() or not FRONTEND_OUTPUT.exists():
        save_output(generate_design(DEFAULT_INPUT))
    server = ReusableServer((HOST, PORT), Handler)
    print(f"Backend running on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
