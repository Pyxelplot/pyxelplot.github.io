"""Hall and mixed (hall + short lobby) floor plans.

Front is v = 0. Left column: [parking] stair, rooms. Right column: living hall, rooms.
A rear band spans the width. A "mixed" plan adds a lobby below the hall.
"""
import random
from functools import lru_cache

AREA = {"suite_master": 19, "suite_bed": 17, "master_bedroom": 14, "bedroom": 12, "kitchen": 9,
        "dining": 10, "study": 9, "bathroom": 3.5, "store": 3, "balcony": 5, "living_room": 14}
MIN_BED_M2 = 150 * 0.3048 ** 2          # clear floor area, inside the walls
SERVICE = ("kitchen", "dining", "study", "store")   # always smaller than the smallest bedroom
LOBBY_W, DOOR_M = 1.1, 1.0


def _shape(w, d):
    return max(w, d) / max(min(w, d), 0.01)


def _touch(a, b):
    """Length of wall shared by two (u0, u1, v0, v1) cells."""
    du, dv = min(a[1], b[1]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[2], b[2])
    return dv if abs(du) < 0.02 else du if abs(dv) < 0.02 else 0.0


def _strip(d):
    """Depth taken by an attached bathroom (same rule as split_suites)."""
    return min(2.2, max(1.5, d * 0.3)) if d >= 3.9 else d * 0.38


def _clear(c, U, V, walls):
    """Width and depth inside the walls of cell c."""
    out, inner = walls[0] / 2, walls[1] / 2
    return (c[1] - c[0] - (out if c[0] < 0.01 else inner) - (out if c[1] > U - 0.01 else inner),
            c[3] - c[2] - (out if c[2] < 0.01 else inner) - (out if c[3] > V - 0.01 else inner))


def _need(t, width):
    """Depth a room needs in a column of this width; bedrooms get at least 150 sq ft."""
    if "bed" not in t and "suite" not in t:
        return max(AREA[t] / width, 1.8)
    d = (MIN_BED_M2 + 0.25) / (width - 0.22) + 0.22
    if "suite" in t:
        d = d / 0.62 if d / 0.62 < 3.9 else d + min(2.2, max(1.5, d / 0.7 * 0.3))
    return max(d, 2.8)


def _fill(types, width, length):
    """Room depths down a column. Spare depth goes to the bedrooms."""
    need = [_need(t, width) for t in types]
    beds = [i for i, t in enumerate(types) if "bed" in t or "suite" in t]
    spare = length - sum(need)
    if spare > 0 and beds:
        for i in beds:
            need[i] += spare / len(beds)
        return need
    return [d * length / sum(need) for d in need]


def _pack(U, V, WL, left, right, rear, head, stair_d, mixed):
    rd = sum(AREA[t] for t in rear) / U * 1.1 if rear else 0.0
    rd = max(rd, 3.6 if any("suite" in t or "bed" in t for t in rear) else 2.2) if rear else 0.0
    for t in rear:   # a bedroom in the rear band must be deep enough for 150 sq ft
        if "bed" in t or "suite" in t:
            w = U * AREA[t] / sum(AREA[x] for x in rear)
            rd = max(rd, _need(t, w), w / 1.7)   # and not a long thin strip
    C = V - rd
    cells = []
    room_l = C - head - stair_d
    if room_l < -0.01 or (not left and room_l > 2.5):
        return None
    stair = (0.0, WL, head, head + stair_d if left else C)
    v = head + stair_d
    for t, d in zip(left, _fill(left, WL, room_l) if left else []):
        cells.append((t, (0.0, WL, v, v + d)))
        v += d
    WR = U - WL
    ur = WL + (LOBBY_W if mixed else 0.0)
    need = [_need(t, U - ur) for t in right]
    H = C - sum(need)
    beds_r = [i for i, t in enumerate(right) if "bed" in t or "suite" in t]
    hall_max = max(4.2, 1.35 * (U - WL))
    if beds_r and H > hall_max:          # spare depth goes to the bedrooms, not the hall
        for i in beds_r:
            need[i] += (H - hall_max) / len(beds_r)
        H = hall_max
    if H < 3.0 or (mixed and not right):
        return None
    hall = (WL, U, 0.0, H)
    v = H
    for t, d in zip(right, need):
        cells.append((t, (ur, U, v, v + d)))
        v += d
    u, total = 0.0, sum(AREA[t] for t in rear)
    for t in rear:
        w = U * AREA[t] / total
        cells.append((t, (u, u + w, C, V)))
        u += w
    lobby = (WL, ur, H, C) if mixed else None
    return stair, hall, lobby, cells


def _cost(plan, WL, U, V, walls):
    stair, hall, lobby, cells = plan
    bad, soft, beds, kitchens, dining = 0, 0.0, [], [], []
    walk = [c for c in (hall, lobby) if c]
    for t, c in cells:
        w, d = c[1] - c[0], c[3] - c[2]
        linked = max(_touch(c, h) for h in walk) >= DOOR_M
        if "suite" in t:
            d -= _strip(d)                          # bathroom strip
        if "suite" in t or "bed" in t:
            cw, cd = _clear(c, U, V, walls)
            if "suite" in t:
                cd -= _strip(c[3] - c[2])
            area = cw * cd
            beds.append(area)
            bad += (area < MIN_BED_M2) + (_shape(w, d) > 1.8) + (not linked)
            soft += 20 * max(0, _shape(w, d) - 1.25)
        else:
            soft += 5 * max(0, _shape(w, d) - (3.0 if t in ("balcony", "bathroom") else 1.6))
            if t == "bathroom":
                bad += (w * d > 8.5) + (_shape(w, d) > 2.3)
                # common bathroom: close to the living room, but never sharing a wall with it
                bad += (_touch(c, hall) > 0.02) + (not (lobby and _touch(c, lobby) >= 0.8))
                soft += 6 * max(0, c[2] - hall[3])
            elif t != "balcony":
                bad += _shape(w, d) > (2.0 if t == "kitchen" else 2.4)
            if t == "kitchen":
                kitchens.append((w * d, c))
                bad += (min(w, d) < 2.0) + (not linked)
            elif t == "dining":
                dining.append(c)
                bad += not linked
            elif t != "balcony":
                bad += (not linked) + (min(w, d) < 1.4)
    for t, c in cells:
        if beds and t in SERVICE:
            cw, cd = _clear(c, U, V, walls)
            bad += cw * cd > min(beds) - 0.2
    for area, c in kitchens:
        if dining:
            soft += 0 if any(_touch(c, d) >= DOOR_M for d in dining) else 15
    hw, hd = hall[1] - hall[0], hall[3] - hall[2]
    bad += (_shape(hw, hd) > 1.85) + (hw < 3.0) + (_touch(stair, hall) < DOOR_M)
    soft += 25 * max(0, _shape(hw, hd) - 1.4) + (4 if lobby else 0)
    return bad, soft


@lru_cache(maxsize=256)
def search(U, V, floors, stair_w, stair_d, head, mixed, walls=(0.3, 0.115), tries=12000):
    """Best rule-abiding cells for every floor with one shared stair, or None."""
    rng = random.Random(1)
    best = None
    widths = [w for w in (stair_w, 2.9, 3.2, 3.4, 3.6, 3.8, 4.0, 4.4, 4.8) if stair_w <= w <= U - 3.0]
    for WL in dict.fromkeys(widths):
        plans, total = [], 0.0
        for fl, types in enumerate(floors):
            units = [t for t in types if t not in ("living_room", "garage")]
            top = None
            for _ in range(tries):
                rng.shuffle(units)
                groups = ([], [], [])
                for t in units:
                    groups[rng.randrange(3)].append(t)
                left, right, rear = groups
                if head and "garage" not in types:   # space in front of the stair upstairs
                    if not left:
                        continue
                plan = _pack(U, V, WL, left, right, rear, head, stair_d, mixed)
                if not plan:
                    continue
                if head and "garage" not in types:
                    first = plan[3][0]
                    if first[0] not in ("balcony", "kitchen", "study", "store", "bathroom"):
                        continue
                    plan[3][0] = (first[0], (0.0, WL, 0.0, head))
                    # the other left rooms move up behind the stair
                    rest = [c for c in plan[3][1:len(left)]]
                    if rest:
                        lo, hi = head + stair_d, rest[-1][1][3]
                        scale = (hi - lo) / (hi - rest[0][1][2])
                        base = rest[0][1][2]
                        plan[3][1:len(left)] = [(t, (a, b, lo + (c - base) * scale, lo + (d - base) * scale))
                                                for t, (a, b, c, d) in rest]
                    elif plan[3][0][1][3] + stair_d < plan[1][3]:
                        pass
                cost = _cost(plan, WL, U, V, walls)
                if top is None or cost < top[0]:
                    top = (cost, plan)
            if top is None or top[0][0]:
                break
            plans.append(top[1])
            total += top[0][1]
        if len(plans) == len(floors) and (best is None or total < best[0]):
            best = (total, plans)
    return best and best[1]
