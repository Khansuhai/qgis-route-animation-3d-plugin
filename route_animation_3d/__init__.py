# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Route Animation 3D for QGIS.

Copyright (C) 2026 Suhail Khan and Tooba Iftikhar. GNU General Public License, version 2 or later.
Parts are ported from GeoLibre, Copyright (c) 2026 Qiusheng Wu, MIT License.
"""


def classFactory(iface):
    from .plugin import RouteAnimation3D

    return RouteAnimation3D(iface)
