# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the sun is, and what its light looks like."""

import math


def sun_position(lng, lat, year, month, day, hour):
    """(azimuth, altitude) in degrees at a local solar hour of the day (0 to 24).

    The hour counts from the sun's own midnight at that place, so no time zone data is
    needed: at 12 the sun is at its highest. Good to about half a degree.
    """
    month_days = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    n = month_days[month - 1] + day + (1 if month > 2 and year % 4 == 0 else 0)
    angle = math.radians(360 / 365.24 * (n + hour / 24 - lng / 360 + 9))
    # Declination from the tilt of the axis, with the first term of the orbit's shape.
    centre = angle + math.radians(1.914) * math.sin(
        math.radians(360 / 365.24 * (n - 3 + hour / 24))
    )
    declination = -math.asin(math.sin(math.radians(23.44)) * math.cos(centre))
    turn = math.radians(15 * (hour - 12))
    la = math.radians(lat)
    sin_alt = math.sin(la) * math.sin(declination) + math.cos(la) * math.cos(
        declination
    ) * math.cos(turn)
    altitude = math.asin(max(-1.0, min(1.0, sin_alt)))
    azimuth = math.atan2(
        -math.cos(declination) * math.sin(turn),
        math.sin(declination) * math.cos(la)
        - math.cos(declination) * math.sin(la) * math.cos(turn),
    )
    return math.degrees(azimuth) % 360.0, math.degrees(altitude)


# altitude: light colour, light strength, sky colour, map tint (r, g, b, opacity)
_STEPS = (
    (-12, (90, 110, 170), 0.18, (10, 14, 34), (6, 10, 40, 0.62)),
    (-4, (150, 130, 170), 0.30, (52, 50, 92), (24, 22, 70, 0.42)),
    (1, (255, 150, 80), 0.60, (244, 160, 110), (255, 110, 30, 0.22)),
    (10, (255, 205, 150), 0.85, (214, 214, 226), (255, 170, 80, 0.10)),
    (25, (255, 246, 232), 1.0, (168, 205, 240), (255, 255, 255, 0.0)),
)


def sunlight(altitude):
    """(light colour, strength, sky colour, map tint) for a height of the sun."""
    if altitude <= _STEPS[0][0]:
        return _STEPS[0][1:]
    for low, high in zip(_STEPS, _STEPS[1:]):
        if altitude <= high[0]:
            t = (altitude - low[0]) / (high[0] - low[0])

            def mix(a, b, t=t):
                if isinstance(a, tuple):
                    return tuple(x + (y - x) * t for x, y in zip(a, b))
                return a + (b - a) * t

            return tuple(mix(a, b) for a, b in zip(low[1:], high[1:]))
    return _STEPS[-1][1:]


def light_direction(azimuth, altitude):
    """Direction the light travels in, as east, north, up. Never quite level."""
    a, h = math.radians(azimuth), math.radians(max(4.0, altitude))
    return (-math.sin(a) * math.cos(h), -math.cos(a) * math.cos(h), -math.sin(h))
