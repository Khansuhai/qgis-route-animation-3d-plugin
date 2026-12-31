# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live 2D view, painted on the map window of QGIS."""

from qgis.gui import QgsMapCanvasItem
from qgis.PyQt.QtCore import QRectF

from . import flat, overlays
from .core import camera


class FlightItem(QgsMapCanvasItem):
    """Trail, marker and overlays on the map canvas."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.setZValue(1000)
        self.scene_data = None

    def boundingRect(self):
        return QRectF(0, 0, self.canvas.width(), self.canvas.height())

    def updatePosition(self):
        self.setPos(0, 0)

    def show_state(self, flight, state, sprites, projection, profile, places):
        self.scene_data = (flight, state, sprites, projection, profile, places)
        self.setPos(0, 0)
        self.update()

    def clear(self):
        self.scene_data = None
        self.update()

    def paint(self, painter, option=None, widget=None):
        if self.scene_data is None:
            return
        flight, state, sprites, projection, profile, places = self.scene_data
        view = canvas_camera(self.canvas, projection)
        width, height = view.size
        flat.tint(painter, width, height, state.sun)
        flat.draw(
            painter,
            flight,
            state,
            sprites,
            view.to_pixel,
            view.turn(state.coord),
            view.meters_per_pixel,
        )
        overlays.draw(painter, width, height, flight, state, view.to_pixel, profile, places)


def canvas_camera(canvas, projection):
    center = canvas.center()
    return flat.FlatCamera(
        projection,
        (center.x(), center.y()),
        canvas.mapUnitsPerPixel(),
        -canvas.rotation(),
        canvas.width(),
        canvas.height(),
    )


def follow(canvas, pose, projection):
    """Bring the map to the camera. QGIS redraws the map each time, so wait for it."""
    if pose is None or canvas.isDrawing():
        return
    center = projection.xy((pose.lng, pose.lat))
    per_pixel = camera.meters_per_pixel(pose.zoom, pose.lat) * projection.unit
    bearing = pose.bearing + projection.north((pose.lng, pose.lat))
    old = canvas_camera(canvas, projection)
    moved = max(abs(center[0] - old.center[0]), abs(center[1] - old.center[1])) / per_pixel
    zoomed = abs(per_pixel / old.map_per_pixel - 1) > 0.01
    turned = abs((bearing - old.bearing + 180) % 360 - 180) > 0.5
    if moved < 2 and not zoomed and not turned:
        return
    canvas.freeze(True)
    canvas.setRotation((-bearing) % 360)
    if zoomed:
        canvas.zoomByFactor(per_pixel / old.map_per_pixel)
    canvas.setCenter(type(canvas.center())(*center))
    canvas.freeze(False)
    canvas.refresh()
