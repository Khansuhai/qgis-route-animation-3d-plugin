# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opens a GPX file as a line layer. QGIS reads the file, so the project finds it again."""

import os

from qgis.core import QgsVectorLayer


class GpxError(Exception):
    """The file has no usable line. The message says why."""


def gpx_layer(path):
    """The tracks of a GPX file, or else its routes, with their heights."""
    name = os.path.splitext(os.path.basename(path))[0]
    for part in ("tracks", "routes"):
        source = "%s|layername=%s|option:ELE_AS_25D=YES" % (path, part)
        layer = QgsVectorLayer(source, name, "ogr")
        if layer.isValid() and layer.featureCount() > 0:
            return layer
    raise GpxError("This file has no GPX track or route that QGIS can read.")
