# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-FileCopyrightText: 2026 Qiusheng Wu (parts from GeoLibre, MIT License)
# SPDX-License-Identifier: GPL-2.0-or-later AND MIT
"""Views of the follow camera and the attitude of the aircraft.

Ported from GeoLibre (MIT, Copyright (c) 2026 Qiusheng Wu):
packages/plugins/src/plugins/route-camera.ts and route-animation-model.ts
"""

import math
from collections import namedtuple

import numpy as np

from .geometry import (
    bearing_between,
    destination,
    haversine,
    point_along,
    wrap180,
    wrap360,
)

VIEWS = ("chase", "birdseye", "left", "right", "front", "orbit", "sweep", "pilot")
EASE_SECONDS = 0.6
PILOT_LOOKAHEAD_M = 300.0
PILOT_EYE_M = 2.0
TURN_SECONDS = 3.0
TURN_SAMPLES = 16
ORBIT_DEG_PER_SEC = 12.0
SIDE_MIN_PITCH = 60.0
ORBIT_MIN_PITCH = 55.0
SWEEP_DEG = 60.0
SWEEP_PERIOD_SEC = 30.0
MAX_PITCH = 85.0
MAX_BANK_DEG = 30.0

FIELD_OF_VIEW = 36.87  # degrees, up and down, the same as MapLibre
REFERENCE_HEIGHT_PX = 800.0  # window height a zoom level is defined for

Pose = namedtuple("Pose", "lng lat zoom pitch bearing altitude")


def meters_per_pixel(zoom, latitude):
    """Ground size of a pixel at a zoom level of a map with 512 px tiles."""
    return 78271.51696402048 * max(0.01, math.cos(math.radians(latitude))) / 2**zoom


def zoom_to_distance(zoom, latitude):
    """Metres from the camera to the point it looks at."""
    return 1.5 * REFERENCE_HEIGHT_PX * meters_per_pixel(zoom, latitude)


def distance_to_zoom(distance, latitude):
    return math.log2(zoom_to_distance(0, latitude) / max(1e-3, distance))


def view_pose(
    view, coord, heading, altitude, pitch, zoom, rotate=True, map_bearing=0.0, elapsed=0.0
):
    """The camera pose of a view that looks at the aircraft from around it."""
    track = heading if rotate else map_bearing
    side = max(pitch, SIDE_MIN_PITCH)
    if view == "birdseye":
        pitch, bearing = 0.0, track
    elif view == "left":
        pitch, bearing = side, heading + 90
    elif view == "right":
        pitch, bearing = side, heading - 90
    elif view == "front":
        pitch, bearing = side, heading + 180
    elif view == "orbit":
        pitch, bearing = max(pitch, ORBIT_MIN_PITCH), heading + ORBIT_DEG_PER_SEC * elapsed
    elif view == "sweep":
        swing = math.sin(2 * math.pi * elapsed / SWEEP_PERIOD_SEC)
        pitch, bearing = side, heading - SWEEP_DEG * swing
    elif view == "pilot":
        bearing = heading
    else:
        bearing = track
    return Pose(coord[0], coord[1], zoom, pitch, wrap360(bearing), altitude)


def eye(pose, share=1.0):
    """(coord, height above the target) of a point between the target and the camera."""
    distance = zoom_to_distance(pose.zoom, pose.lat) * share
    pitch = math.radians(pose.pitch)
    coord = destination((pose.lng, pose.lat), pose.bearing + 180, distance * math.sin(pitch))
    return coord, distance * math.cos(pitch)


def clear_pitch(pose, ground_at, exaggeration=1.0):
    """The pitch from which no mountain hides the aircraft: the wanted one, or steeper."""
    margin = min(60.0, 0.06 * zoom_to_distance(pose.zoom, pose.lat))
    pitch = pose.pitch
    while pitch > 0:
        for share in (1.0, 0.75, 0.5, 0.3):
            coord, above = eye(pose._replace(pitch=pitch), share)
            ground = ground_at(*coord)
            if ground is None:
                continue
            if pose.altitude * exaggeration + above < ground * exaggeration + margin * share:
                break
        else:
            return pitch
        pitch -= 2.5
    return 0.0


def pilot_pose(coord, heading, aircraft_height, ahead_height):
    """The camera in the aircraft, looking at a point 300 m ahead."""
    target = destination(coord, heading, PILOT_LOOKAHEAD_M)
    eye = aircraft_height + PILOT_EYE_M
    min_drop = PILOT_LOOKAHEAD_M * math.tan(math.radians(90 - MAX_PITCH))
    altitude = min(ahead_height, eye - min_drop)
    drop = eye - altitude
    distance = math.hypot(PILOT_LOOKAHEAD_M, drop)
    pitch = math.degrees(math.atan2(PILOT_LOOKAHEAD_M, drop))
    zoom = distance_to_zoom(distance, target[1])
    return Pose(target[0], target[1], zoom, pitch, wrap360(heading), altitude)


def blend(start, end, t):
    """The pose a fraction t of the way, turning the short way round."""
    if t <= 0:
        return start
    if t >= 1:
        return end

    def mix(a, b):
        return a + (b - a) * t

    def turn(a, b):
        return a + (wrap360(b - a + 180) - 180) * t

    return Pose(
        turn(start.lng, end.lng),
        mix(start.lat, end.lat),
        mix(start.zoom, end.zoom),
        mix(start.pitch, end.pitch),
        wrap360(turn(start.bearing, end.bearing)),
        mix(start.altitude, end.altitude),
    )


class Ease:
    """Moves the camera from where a change of view started to the new view."""

    def __init__(self):
        self.start_pose = None
        self.first_target = None
        self.elapsed = 0.0

    @property
    def active(self):
        return self.start_pose is not None

    def start(self, pose):
        self.start_pose, self.first_target, self.elapsed = pose, None, 0.0

    def cancel(self):
        self.start_pose = None

    def apply(self, target, seconds):
        """The pose to show `seconds` after the last call on the way to `target`."""
        if self.start_pose is None:
            return target
        if self.first_target is None:
            self.first_target = target
        else:
            self.elapsed += seconds
        t = self.elapsed / EASE_SECONDS
        if t >= 1:
            self.start_pose = None
            return target
        first, start = self.first_target, self.start_pose
        # Carry the start along with the aircraft, or it would slip out of the middle.
        moved = start._replace(
            lng=start.lng + target.lng - first.lng,
            lat=start.lat + target.lat - first.lat,
            bearing=start.bearing + target.bearing - first.bearing,
            altitude=start.altitude + target.altitude - first.altitude,
        )
        return blend(moved, target, t * t * (3 - 2 * t))


def camera_heading(coords, cumulative, distance, reach):
    """Mean direction of the line over `reach` metres behind and ahead.

    The line changes direction at every point, which would jerk the camera.
    Turns are added up, so a route that comes back the way it went does not flip.
    """
    step = reach / TURN_SAMPLES

    def place(index):
        return point_along(coords, cumulative, index * step)[0]

    first = math.floor((distance - reach) / step)
    start, heading, total, weights = place(first), None, 0.0, 0.0
    for i in range(first, first + 2 * TURN_SAMPLES + 1):
        end = place(i + 1)
        weight = reach - abs((i + 0.5) * step - distance)
        if weight > 0 and start != end:
            bearing = bearing_between(start, end)
            if heading is None:
                heading = bearing
            else:
                heading += wrap360(bearing - heading + 180) - 180
            total += heading * weight
            weights += weight
        start = end
    if weights == 0:
        return point_along(coords, cumulative, distance)[1]
    return wrap360(total / weights)


def attitude(coords, cumulative, distance, heights=None, bank=True):
    """(heading, pitch, roll) in degrees. Nose up and right wing down are positive."""
    if len(coords) < 2:
        return 0.0, 0.0, 0.0
    window = max(5.0, min(1000.0, cumulative[-1] * 0.01))
    (behind, _, h0), (here, _, _), (ahead, _, h1) = (
        point_along(coords, cumulative, distance + d, heights) for d in (-window, 0, window)
    )
    has_in, has_out = behind != here, here != ahead
    heading = 0.0
    if behind != ahead:
        heading = bearing_between(behind, ahead)
    elif has_out:
        heading = bearing_between(here, ahead)
    elif has_in:
        heading = bearing_between(behind, here)
    run = haversine(behind, ahead)
    pitch = math.degrees(math.atan2(h1 - h0, run)) if run > 0 else 0.0
    roll = 0.0
    if bank and has_in and has_out:
        turn = wrap180(bearing_between(here, ahead) - bearing_between(behind, here))
        roll = max(-MAX_BANK_DEG, min(MAX_BANK_DEG, turn))
    return heading, pitch, roll


def model_matrix(heading, pitch, roll, nose_offset=0.0):
    """3x3 matrix from glTF axes (+Y up, nose on +Z) to east, north, up."""
    b, p, r = (math.radians(v) for v in (heading, pitch, roll))
    sb, cb, sp, cp = math.sin(b), math.cos(b), math.sin(p), math.cos(p)
    forward = np.array([sb * cp, cb * cp, sp])
    right0 = np.array([cb, -sb, 0.0])
    up0 = np.array([-sb * sp, -cb * sp, cp])
    right = right0 * math.cos(r) - up0 * math.sin(r)
    up = up0 * math.cos(r) + right0 * math.sin(r)
    left = -right
    t = math.radians(-nose_offset)
    st, ct = math.sin(t), math.cos(t)
    return np.column_stack([left * ct - forward * st, up, left * st + forward * ct])


def camera_axes(pitch, bearing):
    """Unit vectors (forward, right, up) of a camera in east, north, up."""
    p, b = math.radians(pitch), math.radians(bearing)
    forward = np.array([math.sin(b) * math.sin(p), math.cos(b) * math.sin(p), -math.cos(p)])
    right = np.array([math.cos(b), -math.sin(b), 0.0])
    return forward, right, np.cross(right, forward)
