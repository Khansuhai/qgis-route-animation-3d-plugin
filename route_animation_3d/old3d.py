# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The differences of the 3D view before QGIS 3.42, all in one place.

There the scene has its Y axis up instead of Z, and PyQGIS has no classes for the
terrain. The terrain is part of the saved settings though, so it can be set that way.
"""

import numpy as np
from qgis.core import Qgis, QgsProject, QgsReadWriteContext, QgsVector3D
from qgis.PyQt.QtXml import QDomDocument

Y_UP = Qgis.versionInt() < 34200
LIVE_3D = Qgis.versionInt() >= 33600  # plugins cannot open a 3D view before that
# From the axes of the map to those of the scene.
AXES = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]]) if Y_UP else np.eye(3)
TRANSFORM = "Qt3DCore::QTransform" if Y_UP else "QgsGeoTransform"


def vector(x, y, z):
    """A place or a direction on the map, as the 3D scene counts it."""
    return QgsVector3D(*(float(v) for v in AXES @ np.array([x, y, z], float)))


def prepare(target):
    """New settings have no terrain at all, and QGIS then crashes when it saves them."""
    document = QDomDocument()
    element, terrain = document.createElement("qgis3d"), document.createElement("terrain")
    ground = document.createElement("generator")
    ground.setAttribute("type", "flat")
    terrain.appendChild(ground)
    element.appendChild(terrain)
    document.appendChild(element)
    target.readXml(element, QgsReadWriteContext())


def change_saved(target, change, project=None):
    """Edit the settings in the form in which QGIS saves them, and give them back."""
    origin, layers = target.origin(), target.layers()
    document, context = QDomDocument(), QgsReadWriteContext()
    element = target.writeXml(document, context)
    document.appendChild(element)
    place = element.firstChildElement("origin")  # written with too few digits
    for axis in "xyz":
        place.setAttribute(axis, repr(getattr(origin, axis)()))
    change(document, element)
    target.readXml(element, context)
    target.resolveReferences(project or QgsProject.instance())
    target.setLayers(layers)


def set_terrain(target, kind, layer, project, resolution, skirt, scale):
    """kind: flat, or dem with a layer of that project."""

    def change(document, element):
        terrain = element.firstChildElement("terrain")
        old = terrain.firstChildElement("generator")
        new = document.createElement("generator")
        new.setAttribute("type", kind)
        if kind != "flat":
            new.setAttribute("resolution", resolution)
            new.setAttribute("skirt-height", repr(float(skirt)))
        if kind == "dem":
            new.setAttribute("layer", layer.id())
        if old.isNull():
            terrain.appendChild(new)
        else:
            terrain.replaceChild(new, old)

    change_saved(target, change, project)
    target.setTerrainVerticalScale(scale)
