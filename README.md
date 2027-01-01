# Pyxelplot planner (`pyxelplot.github.io`)

Enter a plot size and the rooms you want on each floor, and get up to five conceptual floor plans with walls, doors, windows, stairs and column positions.

Live site: https://pyxelplot.github.io/ · Planner: `/map-genre/`

> **Concept plans only.** These are not construction drawings. An architect and a licensed structural engineer must check any design before it is built.

## Features

- Per-floor room counts, 1 to 5 floors (for example, a shop below and a home above)
- Road facing, setbacks, metres or feet, climate-dependent wall thickness
- Inside or outside staircases, with straight, L or U shapes
- Optional Vastu check, garden and parking
- Ranked designs with a score out of 100, a room table and PNG download per floor
- Light and dark themes, and four sample plots (`?template=compact|family|large|duplex`)

## Architecture

```
Browser (GitHub Pages)                  Python server (Render)
  map-genre/app.js    -- POST /generate --> server.py -> plot_2d.py
  map-genre/plot2d.js <-- JSON: options, rooms, walls, pillars
        |
        +-- localStorage "pyxelplot:design:v6" --> 3D viewer (/3D/)
```

The server returns geometry as data, and the browser draws it on a canvas.

| Path | Purpose |
|---|---|
| `backend/plot_2d.py` | Layout engine, validator, SVG/PNG renderer |
| `backend/server.py` | HTTP API on `ThreadingHTTPServer` |
| `backend/auth.py` | Accounts, e-mail codes, sessions, feedback mail |
| `map-genre/index.html`, `app.js` | Input form, design cards, room table |
| `map-genre/plot2d.*` | Canvas plan viewer and PNG export |
| `map-genre/sketch.js`, `loader.js` | Drawing animations |
| `map-genre/guard.js` | Sign-in prompt on PNG download |
| `map-genre/schema.json` | JSON Schema for the layout output |
| `.github/workflows/static.yml` | Builds and deploys the whole site |

## How the engine works

**Coordinates.** +X is east and +Y is north. Internally, layouts are built in a local frame `(u, v)` of size `U × V` inside the setbacks, then rotated to match the road side.

**Pipeline**

1. `read_inputs` applies defaults and limits.
2. `program` turns each floor's counts into a room list, pairing attached bathrooms with bedrooms.
3. `layout_local` arranges rooms using central, side, front-living or no-corridor patterns.
4. `ranked_designs` repeats this over split ratios, mirroring and room order, and removes duplicates.
5. `build_design` adds columns, doors, windows and walls, then scores the result.
6. Designs that keep private rooms private come first, and the chosen ones must differ noticeably.

**Room proportions**, as room area divided by a reference bedroom area:

| Room | Ratio | Room | Ratio |
|---|---|---|---|
| Living | 1.0 to 2.5 | Dining | 0.5 to 1.2 |
| Kitchen | 0.5 to 1.0 | Bathroom | 0.22 to 0.45 |
| Store | 0.15 to 1.0 | Study | 0.5 to 1.0 |
| Balcony | 0.5 to 2.0 | Master bedroom | 1.0 to 1.5 |

**Walls** (outer / inner, cm): hot 30 / 11.5, humid 23 / 11.5, rainy 30 / 11.5, cold 35 / 15.

**Doors** form a tree rooted at the entrance: each room gets one entry door, chosen by a cost that prefers corridors, then living and dining rooms. Bathrooms never lead anywhere.

**Columns** are placed by greedy farthest-point selection. After the four outer corners, the engine repeatedly takes the candidate farthest from every existing column, until all candidates are within a reach of about 2.8 m (2.4 to 3.3 m, depending on the candidate type). Outer walls are handled before inner ones. Column size grows with floor count, from 230 × 300 mm for one floor to 300 × 600 mm for five.

**Stairs.** With floor height `h`:

```
risers N = ceil(h / 0.175)        riser R = h / N
tread  T = 0.27 m                 comfort check: 2R + T
```

For `h = 3.0 m`: `N = 18`, `R ≈ 167 mm`, `2R + T ≈ 603 mm`. A U-stair of clear width `w = 1.219 m` then needs `2w + 0.10 = 2.54 m` by `8 × 0.27 + w = 3.38 m`.

**Score.** Starts at 100 and subtracts penalties for unreachable rooms (200 each), walk-through private rooms (60), cramped rooms (25 tight, 8 small), poor stair fit, dark rooms, odd proportions, bathrooms beside the living room, excess circulation and unmet Vastu.

## Run locally

Requires Python 3 (tested here on 3.12). Layout generation uses only the standard library.

```bash
git clone https://github.com/Pyxelplot/pyxelplot.github.io
git clone https://github.com/Pyxelplot/pyxelplot-webs   # sibling folder, serves /home
cd pyxelplot.github.io/backend
python3 server.py
```

Open http://127.0.0.1:8002/map-genre/. The server rewrites `output.json` files as you use it, so check `git status` before committing.

The local server does not serve `/3D/`. To test it, copy `map-genre/` and the 3D repo (as `3D/`) into one folder, run `python3 -m http.server 8000` there, and keep the backend running.

Optional extras: `pip install matplotlib` for server-side PNGs, and `pip install -r requirements.txt` for PostgreSQL support.

Command-line rendering:

```bash
python3 plot_2d.py --input output.json --out ../map-genre/plots
```

## Configuration

Set these as environment variables or in `backend/.env` (git-ignored).

| Variable | Use |
|---|---|
| `HOST`, `PORT` | Bind address (default `0.0.0.0:8002`) |
| `DATABASE_URL` | PostgreSQL; without it, SQLite `users.db` |
| `BREVO_API_KEY`, `MAIL_FROM` | Send mail through Brevo |
| `SMTP_HOST`, `SMTP_USER`, `SMTP_PASS` | SMTP over SSL, port 465 |
| `FEEDBACK_TO` | Feedback recipient |

With no mail settings, sign-in codes are printed in the server console and feedback returns an error.

## API

| Method and path | Purpose |
|---|---|
| `POST /generate` | Layouts from form inputs; `option_offset` and `option_count` page through them |
| `GET /health` | Status check |
| `GET /latest`, `/output.json` | Most recently saved design |
| `POST /auth/signup`, `/auth/signin` | Check details and send a code |
| `POST /auth/verify` | Exchange the code for a token |
| `GET /auth/me`, `POST /auth/logout` | Session check and sign out |
| `POST /feedback` | E-mail feedback to the team |

## Security notes

- Passwords are hashed with salted `scrypt`; session tokens are stored as SHA-256 hashes and expire after 7 days.
- Codes have 6 digits, last 10 minutes and allow 5 tries.
- Pending codes and rate limits live in memory, so a restart clears them.
- `/generate` needs no sign-in, and the download prompt is enforced only in the browser.
- The latest design is readable by anyone through `/latest`, so keep personal details out of inputs.

## Deployment

The workflow runs on pushes to `main`. It combines this repo's `map-genre/`, `pyxelplot-webs` (as `/home/`) and `pyxelplot-3D_map` (as `/3D/`) into one GitHub Pages site. The backend is hosted separately at `pyxelplot-backend.onrender.com`.

A push to either of the other two repos does **not** redeploy this site. Run the workflow manually afterwards.

## Known limitations

- `user_notes` are stored but do not affect the layout.
- Sloped terrain adds advice, but the plan is drawn flat.
- `plot_2d.py` defaults `--out` to a `frontend/plots` folder that no longer exists, so pass `--out` explicitly.
- The root `index.html` and `styles.css` are not part of the deployed site.
