# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-FileCopyrightText: 2026 Qiusheng Wu (parts from GeoLibre, MIT License)
# SPDX-License-Identifier: GPL-2.0-or-later AND MIT
"""Planned flights: great-circle legs and smooth height profiles.

Ported from GeoLibre (MIT, Copyright (c) 2026 Qiusheng Wu):
packages/plugins/src/plugins/route-flight-plan.ts and route-flight-plan-feature.ts
"""

import math

from .geometry import EARTH_RADIUS_M, cumulative_distances, haversine, wrap_lng

DEFAULT_HEIGHT_M = 150.0
DEFAULT_TAKEOFF_M = 500.0
DEFAULT_LANDING_M = 500.0
DEFAULT_TRANSITION_M = 200.0
HEIGHT_MIN_M = -500.0
HEIGHT_MAX_M = 20000.0
CLEARANCE_M = 30.0  # kept above the ground outside take-off and landing
SMOOTHING_M = 500.0  # window of the ground average under an above-ground flight
MAX_SEGMENT_M = 1000.0
MAX_PATH_POINTS = 5000
MAX_POINTS = 500
MAX_SEGMENTS = 100
MIN_SEGMENT_M = 0.1
MAX_DISTANCE_M = 1e7
MIN_POINT_GAP_M = 1.0
STEP_VERTEX_GAP_M = 0.05

AIRCRAFT_SPEED_MPS = {"drone": 10.0, "helicopter": 40.0, "plane": 70.0}


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _non_neg(value):
    return float(value) if _finite(value) and value > 0 else 0.0


def _clamp(value, low, high):
    return min(high, max(low, float(value)))


def normalize_plan(value):
    """Turn saved data into a complete plan, or None when it holds no point."""
    if not isinstance(value, dict) or not isinstance(value.get("points"), (list, tuple)):
        return None
    points = []
    for p in value["points"]:
        if len(points) >= MAX_POINTS:
            break
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        if not _finite(p[0]) or not _finite(p[1]) or not -90 <= p[1] <= 90:
            continue
        points.append((wrap_lng(float(p[0])), float(p[1])))
    if not points:
        return None
    mode = "msl" if value.get("mode") == "msl" else "agl"
    low = HEIGHT_MIN_M if mode == "msl" else 0.0

    def height(v):
        return _clamp(v, low, HEIGHT_MAX_M) if _finite(v) else DEFAULT_HEIGHT_M

    def distance(key, fallback):
        v = value.get(key)
        return _clamp(v, 0, MAX_DISTANCE_M) if _finite(v) else fallback

    segments = []
    for s in value.get("segments") or []:
        if len(segments) >= MAX_SEGMENTS:
            break
        if not isinstance(s, dict) or not _finite(s.get("length")) or not _finite(s.get("height")):
            continue
        if s["length"] > 0:
            segments.append(
                {
                    "length": _clamp(s["length"], MIN_SEGMENT_M, MAX_DISTANCE_M),
                    "height": height(s["height"]),
                }
            )
    return {
        "points": points,
        "mode": mode,
        "height": height(value.get("height")),
        "takeoff": distance("takeoff", DEFAULT_TAKEOFF_M),
        "landing": distance("landing", DEFAULT_LANDING_M),
        "segments": segments,
        "transition": distance("transition", DEFAULT_TRANSITION_M),
    }


def _to_vec(p):
    lo, la = math.radians(p[0]), math.radians(p[1])
    return (math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la))


def _from_vec(v):
    return (
        wrap_lng(math.degrees(math.atan2(v[1], v[0]))),
        math.degrees(math.asin(max(-1.0, min(1.0, v[2])))),
    )


def densify_great_circle(points, max_segment=MAX_SEGMENT_M):
    """Add points along the great circle so no leg is longer than `max_segment`."""
    clean = []
    for p in points:
        q = (wrap_lng(p[0]), max(-90.0, min(90.0, p[1])))
        if not clean or haversine(clean[-1], q) >= 1e-6:
            clean.append(q)
    if len(clean) < 2:
        return clean
    out = [clean[0]]
    for a, b in zip(clean, clean[1:]):
        _append_leg(out, a, b, max_segment)
    return out


def _append_leg(out, a, b, max_segment):
    va, vb = _to_vec(a), _to_vec(b)
    dot = sum(x * y for x, y in zip(va, vb))
    w = [vb[k] - dot * va[k] for k in range(3)]
    w_len = math.sqrt(sum(x * x for x in w))
    if w_len < 1e-7 and dot < 0:
        # Exactly opposite points have no single great circle: go through a fixed one.
        px, py, pz = va[1], -va[0], 0.0
        length = math.hypot(px, py)
        if length < 1e-9:
            px, py, pz = 0.0, va[2], -va[1]
            length = math.hypot(py, pz) or 1.0
        via = _from_vec((px / length, py / length, pz / length))
        _append_leg(out, a, via, max_segment)
        _append_leg(out, via, b, max_segment)
        return
    omega = math.atan2(w_len, dot)
    steps = max(1, math.ceil(omega * EARTH_RADIUS_M / max_segment - 1e-9))
    if steps > 1 and w_len > 0:
        u = [x / w_len for x in w]
        for s in range(1, steps):
            c, sn = math.cos(s / steps * omega), math.sin(s / steps * omega)
            out.append(_from_vec([c * va[k] + sn * u[k] for k in range(3)]))
    out.append(b)


def _interpolate(a, b, t):
    va, vb = _to_vec(a), _to_vec(b)
    dot = sum(x * y for x, y in zip(va, vb))
    w = [vb[k] - dot * va[k] for k in range(3)]
    w_len = math.sqrt(sum(x * x for x in w))
    if w_len < 1e-12:
        return a
    ang = t * math.atan2(w_len, dot)
    c, s = math.cos(ang), math.sin(ang)
    return _from_vec([c * va[k] + s * w[k] / w_len for k in range(3)])


def _ramps(total, takeoff, landing):
    takeoff, landing = _non_neg(takeoff), _non_neg(landing)
    if takeoff + landing > total:
        k = total / (takeoff + landing)
        return takeoff * k, landing * k
    return takeoff, landing


def profile_breaks(total, plan):
    """Distances where the height profile bends, so the path gets a point there."""
    if not total > 0:
        return []
    takeoff, landing = _ramps(total, plan["takeoff"], plan["landing"])
    out = []
    if takeoff > 0:
        out.append(takeoff)
    if landing > 0:
        out.append(total - landing)
    lengths = [s["length"] for s in plan["segments"] if s["length"] > 0]
    acc = 0.0
    for a, b in zip(lengths, lengths[1:]):
        acc += a
        half = min(_non_neg(plan["transition"]), a, b) / 2
        if half <= 0:
            out += [acc - STEP_VERTEX_GAP_M, acc + STEP_VERTEX_GAP_M]
            continue
        out += [acc - half + j * 2 * half / 8 for j in range(9)]
    return [d for d in out if 0 < d < total]


def insert_vertices(path, distances):
    """Add a point on the path at each distance; within 0.01 m of a point it is skipped."""
    if len(path) < 2 or not distances:
        return path
    dist = cumulative_distances(path)
    wanted, w = sorted(distances), 0
    out = [path[0]]
    for i in range(1, len(path)):
        d0, d1 = dist[i - 1], dist[i]
        while w < len(wanted) and wanted[w] < d1:
            d = wanted[w]
            w += 1
            if d - d0 < 0.01 or d1 - d < 0.01:
                continue
            out.append(_interpolate(path[i - 1], path[i], (d - d0) / (d1 - d0)))
        out.append(path[i])
    clean = []
    for p in out:
        if not clean or haversine(clean[-1], p) >= 0.01:
            clean.append(p)
    return clean


def fill_ground(ground):
    """Unknown ground (None) takes the nearest known value, or 0 when none is known."""
    out, last = [0.0] * len(ground), None
    for i, g in enumerate(ground):
        if g is not None and math.isfinite(g):
            last = g
        if last is not None:
            out[i] = last
    first = next((i for i, g in enumerate(ground) if g is not None and math.isfinite(g)), 0)
    for i in range(first):
        out[i] = out[first]
    return out


def smooth_ground(dist, ground, window):
    """Moving average of the known ground, each value weighted by the path it covers."""
    filled = fill_ground(ground)
    if window <= 0:
        return filled
    n = len(dist)
    prefix, weight = [0.0] * (n + 1), [0.0] * (n + 1)
    for i, g in enumerate(ground):
        ok = g is not None and math.isfinite(g)
        w = (dist[min(n - 1, i + 1)] - dist[max(0, i - 1)]) / 2 if ok else 0.0
        prefix[i + 1] = prefix[i] + (g * w if ok else 0.0)
        weight[i + 1] = weight[i] + w
    out, lo, hi = [], 0, 0
    for i in range(n):
        while dist[lo] < dist[i] - window / 2:
            lo += 1
        while hi < n and dist[hi] <= dist[i] + window / 2:
            hi += 1
        w = weight[hi] - weight[lo]
        out.append((prefix[hi] - prefix[lo]) / w if w > 0 else filled[i])
    return out


def _profile(plan):
    """Function giving the target height at a distance."""
    segs = [s for s in plan["segments"] if s["length"] > 0]
    if not segs:
        return lambda d: plan["height"]
    ends, acc = [], 0.0
    for s in segs:
        acc += s["length"]
        ends.append(acc)
    eases = [
        (
            ends[k],
            min(plan["transition"], s["length"], segs[k + 1]["length"]) / 2,
            s["height"],
            segs[k + 1]["height"],
        )
        for k, s in enumerate(segs[:-1])
    ]

    def height(d):
        for at, half, start, end in eases:
            if half > 0 and at - half < d < at + half:
                s = (d - (at - half)) / (2 * half)
                return start + (end - start) * (1 - math.cos(math.pi * s)) / 2
        for end, seg in zip(ends, segs):
            if d <= end:
                return seg["height"]
        return segs[-1]["height"]

    return height


def plan_heights(path, ground, plan, clearance=CLEARANCE_M, smoothing=SMOOTHING_M):
    """Heights above sea level along the path. `ground` has one value (or None) a point."""
    n = len(path)
    if n == 0:
        return []
    filled = fill_ground(ground)
    dist = cumulative_distances(path)
    total = dist[-1]
    if n == 1 or not total > 0:
        return filled
    takeoff, landing = _ramps(total, plan["takeoff"], plan["landing"])
    profile = _profile(plan)
    base = smooth_ground(dist, ground, smoothing) if plan["mode"] == "agl" else [0.0] * n
    out = []
    for i, d in enumerate(dist):
        target = profile(d) + base[i]
        if 0 < i < n - 1:
            target = max(target, filled[i] + clearance)
        target = max(target, filled[i])
        t = 0.0 if i in (0, n - 1) else 1.0
        if t and takeoff > 0:
            t = min(t, d / takeoff)
        if t and landing > 0:
            t = min(t, (total - d) / landing)
        out.append(filled[i] + (target - filled[i]) * max(0.0, min(1.0, t)))
    return out


def plan_path(plan):
    """The densified path of a plan, with points where its heights change."""
    rough = sum(haversine(a, b) for a, b in zip(plan["points"], plan["points"][1:]))
    path = densify_great_circle(plan["points"], max(MAX_SEGMENT_M, rough / (MAX_PATH_POINTS - 1)))
    if len(path) < 2:
        return path
    total = cumulative_distances(path)[-1]
    return unwrap(insert_vertices(path, profile_breaks(total, plan)))


def unwrap(path):
    """Make longitudes run on past 180, so a line over the date line goes the short way."""
    out = []
    for lng, lat in path:
        while out and lng - out[-1][0] > 180:
            lng -= 360
        while out and lng - out[-1][0] < -180:
            lng += 360
        out.append((lng, lat))
    return out
