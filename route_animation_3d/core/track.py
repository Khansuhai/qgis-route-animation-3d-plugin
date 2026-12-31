# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The route as it is flown: rounded, with a height at every point."""

from . import camera, flightplan
from .geometry import cumulative_distances, densify, haversine, point_along, round_corners

MIN_STEP_M = 5.0
MAX_TRACK_POINTS = 3000


class Track:
    """A line with heights in metres above sea level."""

    def __init__(self, coords, heights, level=False, on_ground=False):
        self.coords = coords
        self.heights = heights
        self.level = level  # the aircraft rests on the ground and does not pitch
        self.on_ground = level or on_ground  # its heights follow the ground
        self.cumulative = cumulative_distances(coords)
        self.total = self.cumulative[-1] if len(coords) > 1 else 0.0

    def __bool__(self):
        return self.total > 0

    def at(self, distance):
        """(coord, bearing, height)"""
        return point_along(self.coords, self.cumulative, distance, self.heights)

    def attitude(self, distance, bank):
        heights = None if self.level else self.heights
        return camera.attitude(self.coords, self.cumulative, distance, heights, bank)

    def camera_heading(self, distance, speed):
        reach = max(1.0, speed * camera.TURN_SECONDS)
        return camera.camera_heading(self.coords, self.cumulative, distance, reach)


def ground_points(coords, heights, corner):
    """The rounded line with points close enough together to follow the ground."""
    coords, heights = round_corners(coords, heights, corner)
    total = cumulative_distances(coords)[-1] if coords else 0.0
    return densify(coords, heights, max(MIN_STEP_M, total / MAX_TRACK_POINTS))


def absolute_track(coords, heights, corner, scale=1.0, offset=0.0):
    """A track that flies the heights of the line itself."""
    coords, heights = round_corners(coords, heights, corner)
    return Track(coords, [h * scale + offset for h in heights])


def ground_track(coords, ground, above):
    """A track `above` metres over the ground; `ground` has a value or None a point."""
    filled = flightplan.fill_ground(ground)
    if above <= 0:
        return Track(coords, filled, level=True)
    smooth = flightplan.smooth_ground(cumulative_distances(coords), ground, flightplan.SMOOTHING_M)
    heights = [max(s + above, g + above / 2) for s, g in zip(smooth, filled)]
    return Track(coords, heights, on_ground=True)


def nearest_distance(track, coord):
    """(distance along the track, distance from it) of the point nearest to `coord`."""
    best = (0.0, float("inf"))
    step = max(1, len(track.coords) // 1500)
    for i in range(0, len(track.coords), step):
        off = haversine(track.coords[i], coord)
        if off < best[1]:
            best = (track.cumulative[i], off)
    return best
