# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-FileCopyrightText: 2026 Qiusheng Wu (parts from GeoLibre, MIT License)
# SPDX-License-Identifier: GPL-2.0-or-later AND MIT
"""Geometry along a polyline of (lng, lat) points.

Ported from GeoLibre (MIT, Copyright (c) 2026 Qiusheng Wu):
packages/plugins/src/plugins/route-animation-geometry.ts
"""

import math

EARTH_RADIUS_M = 6371008.8

MIN_CORNER_DEG = 2  # smaller turns are left alone
MAX_CORNER_DEG = 175  # larger ones go back along the same line
CORNER_STEP_DEG = 5  # heading change between two points of an arc


def wrap360(degrees):
    return degrees % 360.0


def wrap180(degrees):
    """Wrap an angle into (-180, 180]."""
    wrapped = (degrees + 180.0) % 360.0 - 180.0
    return 180.0 if wrapped == -180.0 else wrapped


def wrap_lng(lng):
    return lng if -180 <= lng < 180 else (lng + 180.0) % 360.0 - 180.0


def lerp(a, b, t):
    return a + (b - a) * t


def haversine(a, b):
    """Great-circle distance between two (lng, lat) points in metres."""
    d_lat = math.radians(b[1] - a[1])
    d_lng = math.radians(b[0] - a[0])
    h = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(a[1])) * math.cos(math.radians(b[1])) * math.sin(d_lng / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def bearing_between(a, b):
    """Initial bearing from a to b, 0 = north, clockwise, in [0, 360)."""
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    d_lng = math.radians(b[0] - a[0])
    y = math.sin(d_lng) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(d_lng)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def destination(coord, bearing, meters):
    """The point `meters` from `coord` along a great circle."""
    angle = meters / EARTH_RADIUS_M
    lat, heading = math.radians(coord[1]), math.radians(bearing)
    sin_lat = math.sin(lat) * math.cos(angle) + math.cos(lat) * math.sin(angle) * math.cos(heading)
    turned = math.atan2(
        math.sin(heading) * math.sin(angle) * math.cos(lat),
        math.cos(angle) - math.sin(lat) * sin_lat,
    )
    return (
        coord[0] + math.degrees(turned),
        math.degrees(math.asin(max(-1.0, min(1.0, sin_lat)))),
    )


def cumulative_distances(coords):
    out, total = [], 0.0
    for i, coord in enumerate(coords):
        if i:
            total += haversine(coords[i - 1], coord)
        out.append(total)
    return out


def segment_at(cumulative, distance):
    """Smallest i in [1, n-1] with cumulative[i] >= distance."""
    lo, hi = 1, len(cumulative) - 1
    while lo < hi:
        mid = (lo + hi) >> 1
        if cumulative[mid] < distance:
            lo = mid + 1
        else:
            hi = mid
    return lo


def point_along(coords, cumulative, distance, heights=None):
    """(coord, bearing, height) at a distance along the line, clamped to its ends."""
    if not coords:
        return (0.0, 0.0), 0.0, 0.0
    if len(coords) == 1:
        return coords[0], 0.0, heights[0] if heights else 0.0
    distance = max(0.0, min(distance, cumulative[-1]))
    i = segment_at(cumulative, distance)
    length = cumulative[i] - cumulative[i - 1]
    t = 0.0 if length == 0 else (distance - cumulative[i - 1]) / length
    a, b = coords[i - 1], coords[i]
    height = lerp(heights[i - 1], heights[i], t) if heights else 0.0
    return (lerp(a[0], b[0], t), lerp(a[1], b[1], t)), bearing_between(a, b), height


def _corner_angle(before, corner, after):
    if abs(corner[0] - before[0]) > 180 or abs(after[0] - corner[0]) > 180:
        return 0.0
    scale = math.cos(math.radians(corner[1]))
    x1, y1 = (corner[0] - before[0]) * scale, corner[1] - before[1]
    x2, y2 = (after[0] - corner[0]) * scale, after[1] - corner[1]
    return math.degrees(abs(math.atan2(x1 * y2 - y1 * x2, x1 * x2 + y1 * y2)))


def round_corners(coords, heights, meters):
    """Replace sharp corners with arcs that start `meters` before each corner.

    An arc never passes the middle of a leg, so two arcs cannot overlap.
    """
    if not meters > 0 or len(coords) < 3:
        return coords, heights
    points = []
    for (lng, lat), z in zip(coords, heights):
        if not points or points[-1] != (lng, lat, z):
            points.append((lng, lat, z))
    out = points[:1]
    for i in range(1, len(points) - 1):
        before, corner, after = points[i - 1 : i + 2]
        length_in, length_out = haversine(before, corner), haversine(corner, after)
        turn = _corner_angle(before, corner, after)
        reach = min(meters, length_in / 2, length_out / 2)
        if reach == 0 or turn < MIN_CORNER_DEG or turn > MAX_CORNER_DEG:
            out.append(corner)
            continue
        start = [lerp(c, b, reach / length_in) for c, b in zip(corner, before)]
        end = [lerp(c, a, reach / length_out) for c, a in zip(corner, after)]
        # A quadratic curve with this weight on the corner is a circular arc.
        weight = math.cos(math.radians(turn / 2))
        steps = max(2, math.ceil(turn / CORNER_STEP_DEG))
        for step in range(steps + 1):
            t = step / steps
            a, b, c = (1 - t) ** 2, 2 * t * (1 - t) * weight, t**2
            out.append(
                tuple((a * start[k] + b * corner[k] + c * end[k]) / (a + b + c) for k in range(3))
            )
    if len(points) > 1:
        out.append(points[-1])
    return [(p[0], p[1]) for p in out], [p[2] for p in out]


def densify(coords, heights, max_step):
    """Add points so no leg is longer than `max_step` metres (straight in lng/lat)."""
    if len(coords) < 2:
        return list(coords), list(heights)
    out_c, out_h = [coords[0]], [heights[0]]
    for i in range(1, len(coords)):
        a, b = coords[i - 1], coords[i]
        steps = max(1, math.ceil(haversine(a, b) / max_step - 1e-9))
        for s in range(1, steps + 1):
            t = s / steps
            out_c.append((lerp(a[0], b[0], t), lerp(a[1], b[1], t)) if s < steps else b)
            out_h.append(lerp(heights[i - 1], heights[i], t))
    return out_c, out_h
