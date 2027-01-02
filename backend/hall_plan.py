"""Hall and mixed (hall + short lobby) floor plans.

Front is v = 0. Left column: [parking] stair, rooms. Right column: living hall, rooms.
A rear band spans the width. A "mixed" plan adds a lobby below the hall.
"""
import random
from functools import lru_cache

AREA = {"suite_master": 19, "suite_bed": 17, "master_bedroom": 14, "bedroom": 12, "kitchen": 9,
        "dining": 10, "study": 9, "bathroom": 3.5, "store": 3, "balcony": 5, "living_room": 14}
MIN_BED_M2 = 110 * 0.3048 ** 2
LOBBY_W, DOOR_M = 1.1, 1.0


def _shape(w, d):
    return max(w, d) / max(min(w, d), 0.01)


def _touch(a, b):
    """Length of wall shared by two (u0, u1, v0, v1) cells."""
    du, dv = min(a[1], b[1]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[2], b[2])
    return dv if abs(du) < 0.02 else du if abs(dv) < 0.02 else 0.0


def _pack(U, V, WL, left, right, rear, head, stair_d, mixed):
    rd = sum(AREA[t] for t in rear) / U * 1.1 if rear else 0.0
    rd = max(rd, 3.6 if any("suite" in t or "bed" in t for t in rear) else 2.2) if rear else 0.0
    C = V - rd
    cells = []
    room_l = C - head - stair_d
    if room_l < -0.01 or (not left and room_l > 2.5):
        return None
    stair = (0.0, WL, head, head + stair_d if left else C)
    v, total = head + stair_d, sum(AREA[t] for t in left)
    for t in left:
        d = room_l * AREA[t] / total
        cells.append((t, (0.0, WL, v, v + d)))
        v += d
    WR = U - WL
    ur = WL + (LOBBY_W if mixed else 0.0)
    need = [max(AREA[t] / (U - ur), 1.8) for t in right]
    H = C - sum(need)
    if right and H > 0.55 * V:          # do not leave the spare depth all to the hall
        grow = (H - 0.55 * V) / sum(need)
        need = [d * (1 + grow) for d in need]
        H = C - sum(need)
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


def _cost(plan, WL, U):
    stair, hall, lobby, cells = plan
    bad, soft, beds, kitchens, dining = 0, 0.0, [], [], []
    walk = [c for c in (hall, lobby) if c]
    for t, c in cells:
        w, d = c[1] - c[0], c[3] - c[2]
        linked = max(_touch(c, h) for h in walk) >= DOOR_M
        if "suite" in t:
            d -= min(2.2, max(1.5, d * 0.3))       # bathroom strip
        if "suite" in t or "bed" in t:
            area = w * d
            beds.append(area)
            bad += (area < MIN_BED_M2) + (_shape(w, d) > 1.36) + (not linked)
            soft += 20 * max(0, _shape(w, d) - 1.1) + 2 * max(0, MIN_BED_M2 - area) + max(0, area - 22)
        else:
            soft += 5 * max(0, _shape(w, d) - (3.0 if t in ("balcony", "bathroom") else 1.6))
            if t == "bathroom":
                bad += (w * d > 8.5) + (_shape(w, d) > 2.3)
            elif t != "balcony":
                bad += _shape(w, d) > 2.0
            if t == "kitchen":
                kitchens.append((w * d, c))
                bad += (min(w, d) < 2.0) + (not linked)
            elif t == "dining":
                dining.append(c)
                bad += not linked
            elif t != "balcony":
                bad += (not linked) + (min(w, d) < 1.4)
    for area, c in kitchens:
        bad += bool(beds) and area > min(beds) + 0.3
        if dining:
            soft += 0 if any(_touch(c, d) >= DOOR_M for d in dining) else 15
    hw, hd = hall[1] - hall[0], hall[3] - hall[2]
    bad += (_shape(hw, hd) > 1.85) + (hw < 3.0) + (_touch(stair, hall) < DOOR_M)
    soft += 25 * max(0, _shape(hw, hd) - 1.4) + (4 if lobby else 0)
    return bad, soft


@lru_cache(maxsize=256)
def search(U, V, floors, stair_w, stair_d, head, mixed, tries=7000):
    """Best rule-abiding cells for every floor with one shared stair, or None."""
    rng = random.Random(1)
    best = None
    widths = [w for w in (stair_w, 3.2, 3.6, 4.0, 4.4, 4.8) if stair_w <= w <= U - 3.0]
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
                cost = _cost(plan, WL, U)
                if top is None or cost < top[0]:
                    top = (cost, plan)
            if top is None or top[0][0]:
                break
            plans.append(top[1])
            total += top[0][1]
        if len(plans) == len(floors) and (best is None or total < best[0]):
            best = (total, plans)
    return best and best[1]
