# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""One run along a track: where the aircraft and the camera are at each moment."""

import math
from collections import namedtuple

from . import camera, sun

State = namedtuple(
    "State",
    "distance coord bearing height attitude pose pilot seconds progress sun",
)


class Flight:
    """Used by the live view and the video export, which only differ in their clock."""

    def __init__(self, track, settings, progress=None):
        self.track = track
        self.settings = settings
        self.progress = settings["progress"] if progress is None else progress
        self.seconds = 0.0  # time played, which turns the rotors
        self.view_seconds = 0.0  # time played in this view, for Orbit and Sweep
        self.ease = camera.Ease()
        self.last_pose = None
        self.map_bearing = 0.0
        self.ground_at = None  # function (lng, lat) -> height, to keep the camera above ground
        self.steeper = 0.0  # degrees the camera looks down more, to see over a mountain

    @property
    def duration(self):
        return self.track.total / self.settings["speed"]

    def update(self, settings, ease=True):
        """Take over changed settings. A new view starts with an ease."""
        old, self.settings = self.settings, settings
        if settings["view"] != old["view"] or (settings["follow"] and not old["follow"]):
            self.view_seconds = 0.0
            if ease and old["follow"] and settings["follow"] and self.last_pose:
                self.ease.start(self.last_pose)
            else:
                self.ease.cancel()

    def advance(self, seconds):
        """Play on. Returns False when the end is reached and the flight does not loop."""
        self.seconds += seconds
        self.view_seconds += seconds
        if not self.track:
            return False
        self.progress += seconds * self.settings["speed"] / self.track.total
        if self.progress >= 1:
            if self.settings["loop"]:
                self.progress %= 1
            else:
                self.progress = 1.0
                return False
        return True

    def state(self, frame_seconds=0.0, map_bearing=None):
        """The state now. `frame_seconds` is the time since the last call, for the ease."""
        s, track = self.settings, self.track
        if map_bearing is not None:
            self.map_bearing = map_bearing
        distance = self.progress * track.total
        coord, bearing, height = track.at(distance)
        pose, pilot = None, False
        if s["follow"]:
            heading = track.camera_heading(distance, s["speed"])
            if s["view"] == "pilot":
                ahead = track.at(min(distance + camera.PILOT_LOOKAHEAD_M, track.total))[2]
                pose, pilot = camera.pilot_pose(coord, heading, height, ahead), True
            else:
                pose = camera.view_pose(
                    s["view"],
                    coord,
                    heading,
                    height,
                    s["follow_pitch"],
                    s["follow_zoom"],
                    s["follow_rotate"],
                    self.map_bearing,
                    self.view_seconds,
                )
                if s["view"] != "birdseye":
                    pose = self._clear(pose, frame_seconds)
            pose = self.ease.apply(pose, frame_seconds)
        self.last_pose = pose
        return State(
            distance,
            coord,
            bearing,
            height,
            track.attitude(distance, s["bank"]),
            pose,
            pilot,
            self.seconds,
            self.progress,
            self.sun(coord),
        )

    def _clear(self, pose, seconds):
        """Move the camera up, softly, when the ground would be in the way."""
        if self.ground_at is None:
            return pose
        clear = camera.clear_pitch(pose, self.ground_at, self.settings["exaggeration"])
        wanted = pose.pitch - clear
        if seconds > 0:
            time = 0.3 if wanted > self.steeper else 1.5
            self.steeper += (wanted - self.steeper) * (1 - math.exp(-seconds / time))
        else:
            self.steeper = wanted
        return pose._replace(pitch=max(0.0, pose.pitch - self.steeper))

    def sun(self, coord):
        """(azimuth, altitude) of the sun, or None when sunlight is off."""
        s = self.settings
        if not s["sun"]:
            return None
        year, month, day = (int(v) for v in s["sun_date"].split("-"))
        hours = s["sun_end"] - s["sun_start"]
        if hours < 0:
            hours += 24
        hour = (s["sun_start"] + hours * self.progress) % 24
        return sun.sun_position(coord[0], coord[1], year, max(1, min(12, month)), day, hour)

    def marker_size(self, model, meters_per_pixel):
        """Metres for one unit of the marker's mesh."""
        s = self.settings
        if s["marker"] == "arrow":
            return 34 * meters_per_pixel
        if s["marker"] == "point":
            return 18 * meters_per_pixel
        return model_size(s["aircraft"], s["model_scale"], model, meters_per_pixel)


def model_size(aircraft, scale, model, meters_per_pixel):
    """Real size of the aircraft, but never too small to see."""
    from .models import AIRCRAFT_LENGTH_M, MIN_PIXELS

    if aircraft in AIRCRAFT_LENGTH_M:
        scale = max(0.25, min(4.0, scale))
        return max(AIRCRAFT_LENGTH_M[aircraft] * scale, MIN_PIXELS * scale * meters_per_pixel)
    length = max(1e-6, float(math.dist(model.points.min(axis=0), model.points.max(axis=0))))
    return max(scale, MIN_PIXELS * meters_per_pixel / length)
