# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clicks on the map become the points of a flight plan."""

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject
from qgis.gui import QgsMapToolEmitPoint
from qgis.PyQt.QtCore import Qt


class PlanTool(QgsMapToolEmitPoint):
    def __init__(self, canvas, controller):
        super().__init__(canvas)
        self.controller = controller
        self.setCursor(Qt.CursorShape.CrossCursor)

    def canvasReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            self.canvas().unsetMapTool(self)
            return
        transform = QgsCoordinateTransform(
            self.canvas().mapSettings().destinationCrs(),
            QgsCoordinateReferenceSystem("EPSG:4326"),
            QgsProject.instance(),
        )
        point = transform.transform(event.mapPoint())
        self.controller.add_plan_point(point.x(), point.y())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.controller.undo_plan_point()
            event.accept()
        elif event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.canvas().unsetMapTool(self)
            event.accept()
