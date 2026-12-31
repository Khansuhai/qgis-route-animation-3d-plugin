# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-FileCopyrightText: 2026 Qiusheng Wu (parts from GeoLibre, MIT License)
# SPDX-License-Identifier: GPL-2.0-or-later AND MIT
"""Everything the panel can change, with its limits. Saved in the QGIS project."""

import math
import re

from . import camera, flightplan

MARKERS = ("model", "arrow", "point", "none")
AIRCRAFT = ("drone", "plane", "helicopter", "custom")
RESOLUTIONS = {
    "screen": None,
    "2160p": 2160,
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
    "360p": 360,
    "180p": 180,
}
SHAPES = {"wide": (16, 9), "vertical": (9, 16), "square": (1, 1), "portrait": (4, 5)}
FORMATS = ("mp4", "pptx", "avi", "png")
FRAME_RATES = (24, 30, 60)

DEFAULTS = {
    "layer_id": "",
    "speed": 60.0,
    "speed_manual": False,
    "loop": True,
    "progress": 0.0,
    "follow": True,
    "follow_pitch": 60.0,
    "follow_zoom": 15.0,
    "follow_rotate": True,
    "view": "chase",
    "marker": "model",
    "trail": True,
    "route_line": True,
    "color": "#2563eb",
    "aircraft": "drone",
    "model_path": "",
    "model_scale": 1.0,
    "bank": True,
    "nose": 0.0,
    "corner": 0.0,
    "plan": None,
    # Heights of a line layer
    "height_mode": "auto",  # auto, ground, z
    "above_ground": 0.0,
    "z_scale": 1.0,
    "z_offset": 0.0,
    # Ground
    "terrain": "online",  # online, layer, flat
    "terrain_layer": "",
    "exaggeration": 1.0,
    # Sun
    "sun": False,
    "sun_date": "2026-06-21",
    "sun_start": 9.0,
    "sun_end": 9.0,
    "shadows": True,
    # Extras drawn on the picture
    "profile": False,
    "places": False,
    "places_layer": "",
    "places_field": "",
    "places_reach": 3000.0,
    "title": "",
    "credit": "",
    # Video
    "video_view": "3d",
    "resolution": "1080p",
    "shape": "wide",
    "fps": 30,
    "format": "mp4",
}

LIMITS = {
    "speed": (1, 1000),
    "progress": (0, 1),
    "follow_pitch": (0, camera.MAX_PITCH),
    "follow_zoom": (1, 22),
    "model_scale": (0.01, 10000),
    "nose": (-180, 180),
    "corner": (0, 1000),
    "above_ground": (0, 20000),
    "z_scale": (0, 100),
    "z_offset": (-10000, 20000),
    "exaggeration": (0.1, 10),
    "sun_start": (0, 24),
    "sun_end": (0, 24),
    "places_reach": (50, 100000),
}
CHOICES = {
    "view": camera.VIEWS,
    "marker": MARKERS,
    "aircraft": AIRCRAFT,
    "height_mode": ("auto", "ground", "z"),
    "terrain": ("online", "layer", "flat"),
    "resolution": tuple(RESOLUTIONS),
    "shape": tuple(SHAPES),
    "fps": FRAME_RATES,
    "format": FORMATS,
    "video_view": ("3d", "2d"),
}
PATTERNS = {"color": r"#[0-9a-fA-F]{6}", "sun_date": r"\d{4}-\d{2}-\d{2}"}


def normalize(value):
    """Complete, valid settings from anything a project file may hold."""
    value = value if isinstance(value, dict) else {}
    out = {}
    for key, default in DEFAULTS.items():
        v = value.get(key, default)
        if key == "plan":
            v = flightplan.normalize_plan(v)
        elif key in CHOICES:
            v = v if v in CHOICES[key] else default
        elif isinstance(default, bool):
            v = v if isinstance(v, bool) else default
        elif isinstance(default, float):
            good = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            low, high = LIMITS[key]
            v = min(high, max(low, float(v))) if good else default
        elif not isinstance(v, str) or (key in PATTERNS and not re.fullmatch(PATTERNS[key], v)):
            v = default
        out[key] = v
    return out


def video_size(resolution, shape, screen):
    """(width, height) in even pixels. `screen` is the size of the map window."""
    short = RESOLUTIONS[resolution]
    if short is None:
        width, height = screen
    else:
        a, b = SHAPES[shape]
        width = short if a <= b else short * a / b
        height = short if b <= a else short * b / a
    # H.264 needs even sizes. 480p is 854 wide, as in GeoLibre.
    return max(2, 2 * math.ceil(width / 2 - 1e-6)), max(2, 2 * math.ceil(height / 2 - 1e-6))
