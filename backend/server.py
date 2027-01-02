#!/usr/bin/env python3
import json
from functools import lru_cache
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import mimetypes
import auth
from plot_2d import MAX_DESIGNS, generate_layout, generate_plots

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "map-genre"
HOME_DIR = BASE_DIR.parent.parent / "pyxelplot-webs"
BACKEND_OUTPUT = BASE_DIR / "output.json"
FRONTEND_OUTPUT = FRONTEND_DIR / "output.json"
import os
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8002"))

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
    "corridors": 1,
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
    data = raw_payload if isinstance(raw_payload, dict) else {}
    offset = max(0, int(data.get("option_offset") or 0))
    count = min(3, max(1, int(data.get("option_count") or 3)))
    inputs = {k: v for k, v in data.items() if k not in ("option_offset", "option_count")}
    result = _all_designs(json.dumps(inputs, sort_keys=True))
    options = result["options"][offset:offset + count]
    reply = {"input": result["input"], "options": options,
             "has_more": offset + len(options) < len(result["options"])}
    if options:
        reply.update({k: options[0][k] for k in ("walls", "summary", "rooms", "pillars")})
    return reply


@lru_cache(maxsize=8)
def _all_designs(inputs_json):
    """Every design for one set of inputs, kept so "more designs" needs no second run."""
    return generate_layout(json.loads(inputs_json), 0, MAX_DESIGNS)


def payload_offset(payload):
    return isinstance(payload, dict) and int(payload.get("option_offset") or 0) > 0


def save_output(data):
    serialized = json.dumps(data, indent=2)
    BACKEND_OUTPUT.write_text(serialized, encoding="utf-8")
    if FRONTEND_DIR.exists():
        FRONTEND_OUTPUT.write_text(serialized, encoding="utf-8")
        try:
            generate_plots(BACKEND_OUTPUT, FRONTEND_DIR / "plots")
        except Exception as exc:
            print(f"2D plot warning: {exc}", flush=True)


class ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_json(self, code, data):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(code)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _token(self):
        return self.headers.get("Authorization", "").removeprefix("Bearer ")

    def _static(self, path):
        for prefix, root in (("/home", HOME_DIR), ("/map-genre", FRONTEND_DIR)):
            if path == prefix:
                return self._redirect(prefix + "/")
            if path.startswith(prefix + "/"):
                file = (root / (path[len(prefix) + 1:] or "index.html")).resolve()
                if "/." in path or not file.is_relative_to(root.resolve()) or not file.is_file():
                    return self._send_json(404, {"error": "Not found"})
                body = file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
        self._send_json(404, {"error": "Not found"})

    def _redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_HEAD(self):
        path = self.path.split("?")[0]
        self.send_response(200 if path in ("/", "/health", "/output.json", "/latest") else 404)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            return self._redirect("/home/")
        if path == "/auth/me":
            name = auth.who(self._token())
            return self._send_json(200 if name else 401, {"name": name})
        if path == "/health":
            self._send_json(200, {"status": "ok", "service": "habitat-studio-backend", "port": PORT})
        elif path in ("/output.json", "/latest"):
            if BACKEND_OUTPUT.exists():
                self._send_json(200, json.loads(BACKEND_OUTPUT.read_text(encoding="utf-8")))
            else:
                self._send_json(404, {"error": "output.json not generated yet"})
        else:
            self._static(path)

    def _auth(self, path):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= (16384 if path == "/feedback" else 4096):
                raise ValueError("Request too large.")
            data = json.loads(self.rfile.read(length) or "{}")
            if path == "/feedback":
                auth.feedback(data)
                return self._send_json(200, {"sent": True})
            if path == "/auth/logout":
                auth.logout(self._token())
                return self._send_json(200, {})
            if path == "/auth/verify":
                return self._send_json(200, {"token": auth.verify(data)})
            if path in ("/auth/signup", "/auth/signin"):
                auth.start(path.rsplit("/", 1)[1], data)
                return self._send_json(200, {"sent": True})
            self._send_json(404, {"error": "Not found"})
        except (ValueError, AttributeError) as exc:
            self._send_json(400, {"error": str(exc)})
        except OSError:
            self._send_json(502, {"error": "Could not send the e-mail. Check the server's mail settings."})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path.startswith("/auth/") or path == "/feedback":
            return self._auth(path)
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
        try:
            result = generate_design(payload)
        except (ValueError, TypeError) as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, result)
        # A local copy for development only. The live site never reads it, and drawing it is slow.
        if result["options"] and not payload_offset(payload) and not os.environ.get("RENDER"):
            save_output(result)


if __name__ == "__main__":
    if not BACKEND_OUTPUT.exists() or not FRONTEND_OUTPUT.exists():
        save_output(generate_design(DEFAULT_INPUT))
    server = ReusableServer((HOST, PORT), Handler)
    print(f"Backend running on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
