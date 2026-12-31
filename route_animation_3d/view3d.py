# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live 3D window: QGIS's own 3D view, with the aircraft and camera moved every tick.

Rebuilding a layer for every frame would flicker. The meshes are loaded once
instead, and the transform of each mesh in the scene is set to where it belongs.
"""

import time

import numpy as np
from qgis._3d import Qgs3DMapScene
from qgis.core import QgsProject, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QMatrix4x4
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDockWidget

from . import old3d, scene
from .core import camera

NAME = "Route Animation 3D"
# Tiny triangles this far down and up keep QGIS from hiding a mesh that has moved away
# from the place where it was loaded.
REACH_DOWN, REACH_UP = -12000.0, 60000.0
KEEP_SECONDS = 60  # how long a replaced layer is kept
CLOSE_SECONDS = 15  # how long a closing window may take to finish loading


class _Item:
    """A layer that is drawn once and then moved."""

    def __init__(self, layer, kind, part=0):
        self.layer, self.kind, self.part = layer, kind, part
        self.entity = None
        self.pieces = []  # [transform, offset of its vertices from home, mesh, instances]

    @property
    def lost(self):
        """QGIS builds the scene again when the terrain or the extent changes."""
        return self.entity is None or sip.isdeleted(self.entity)


class View3D(QObject):
    closed = pyqtSignal()

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.canvas = None
        self.projection = None
        self.items = []
        self._old = []
        self.model = None
        self.home = np.zeros(3)
        self._busy = self._closing = False
        self._look = self._light = None
        self._track = self._settings = None
        self._relink = QTimer(self)
        self._relink.setSingleShot(True)
        self._relink.setInterval(50)
        self._relink.timeout.connect(self._restore_layers)

    @property
    def is_open(self):
        return self.canvas is not None

    def open(self):
        """Open the window. Returns False when QGIS refuses, as it does for degrees."""
        if self.canvas is None:
            self._forget()
            canvas = self.iface.createNewMapCanvas3D(NAME)
            if canvas is None or canvas.scene() is None:
                return False
            self.canvas = canvas
            canvas.destroyed.connect(self._gone)
            canvas.mapSettings().layersChanged.connect(self._layers_changed)
            QgsProject.instance().aboutToBeCleared.connect(self._project_closing)
            self._watch_window()
        return True

    def _watch_window(self):
        """Hear about the window's own close button, also after it was docked or undocked."""
        for widget in QApplication.allWidgets():
            if widget.metaObject().className() != "Qgs3DMapCanvasWidget":
                continue
            window = widget
            while window is not None and not isinstance(window, (QDialog, QDockWidget)):
                window = window.parentWidget()
            if window is not None and window.windowTitle() == NAME:
                widget.installEventFilter(self)
                window.installEventFilter(self)

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.Close:
            self._finish_loading()
            self._stop_terrain()
        elif event.type() == QEvent.Type.ParentChange and self.canvas is not None:
            QTimer.singleShot(0, self._watch_window)
        return False

    def _finish_loading(self):
        """Closing a window that still loads its ground crashed QGIS 3.38 now and then."""
        if self.canvas is None or sip.isdeleted(self.canvas) or self._closing:
            return
        self._closing = True  # the camera stands still, or there is always more to load
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        text = self.tr("The 3D window closes as soon as its map has loaded.")
        self.iface.statusBarIface().showMessage(text, CLOSE_SECONDS * 1000)
        loop, until = QEventLoop(), time.monotonic() + CLOSE_SECONDS
        try:
            while time.monotonic() < until and self.canvas is not None:
                if sip.isdeleted(self.canvas):
                    break
                state = self.canvas.scene().sceneState()
                if state == Qgs3DMapScene.SceneState.Ready:
                    break
                QTimer.singleShot(20, loop.quit)
                loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            QApplication.restoreOverrideCursor()
            self.iface.statusBarIface().clearMessage()
            self._closing = False

    def _stop_terrain(self):
        """QGIS crashes when a 3D view goes away, or gets another extent or terrain, while
        its terrain is still loading. Without terrain it waits for that to end."""
        if self.canvas is not None and not sip.isdeleted(self.canvas):
            self._relink.stop()
            self.canvas.mapSettings().setTerrainRenderingEnabled(False)

    def close(self):
        self._finish_loading()
        if self.canvas is not None:
            self._stop_terrain()
            self._forget()
        self._gone()

    def _project_closing(self):
        """QGIS deletes the layers next, and a scene that still has them crashes."""
        if not sip.isdeleted(self.canvas):
            self._busy = True
            self.canvas.mapSettings().setLayers([])
            self._busy = False
            self._stop_terrain()
        self._gone()
        # Closing the window saves it in the project, which crashes while another one opens.
        QTimer.singleShot(0, self._forget)

    def forget_saved(self):
        """QGIS opens the window of a saved project again, but without anything of ours."""
        if old3d.LIVE_3D:
            QTimer.singleShot(0, lambda: None if self.is_open else self._forget())

    def _forget(self):
        """Drop the view that QGIS keeps in the project, or the next one gets another name."""
        self.iface.closeMapCanvas3D(NAME)
        QgsProject.instance().viewsManager().remove3DView(NAME)

    def _gone(self, *_):
        if self.canvas is None:
            return
        self.canvas = None
        QgsProject.instance().aboutToBeCleared.disconnect(self._project_closing)
        # QGIS takes the scene apart later, so the layers have to outlive this call.
        self._retire()
        self.items, self._look = [], None
        self.closed.emit()

    def _retire(self):
        """Keep replaced layers for a while: QGIS may still be loading them and cannot be asked."""
        now = time.monotonic()
        self._old = [old for old in self._old if now - old[0] < KEEP_SECONDS]
        self._old.append((now, [item.layer for item in self.items]))

    # -- building -----------------------------------------------------------------

    def build(self, flight, model):
        """Load the marker, the trail and the route line of a flight."""
        if self.canvas is None or not flight.track:
            return
        settings, track = flight.settings, flight.track
        map_settings = self.canvas.mapSettings()
        middle = track.at(track.total / 2)[0]
        self.projection = scene.Projection(map_settings.crs(), middle, settings["exaggeration"])
        self.model, self._track, self._settings = model, track, settings
        extent = scene.route_extent(track, self.projection)
        if not _same_extent(extent, map_settings.extent()):
            self._stop_terrain()
            map_settings.setExtent(extent)
            self._look = None  # brings the terrain back
        self.set_look(settings, flight.sun(track.at(0)[0]))
        self.home = np.array([extent.center().x(), extent.center().y(), 0.0])
        items = []
        if model is not None:
            for i, part in enumerate(model.parts):
                items.append(_Item(self._part_layer(part, i, extent, settings), "part", i))
        points = self._line_points(track)
        step = [self.home, self.home + [0, 1000.0, 0]]
        bits = [triangle[:2] for triangle in _far_corners(extent)]
        # Each line is cut at the aircraft. The bit up to the cut is a line of its own.
        if settings["trail"]:
            look = ("trail", settings["color"], 5)
            items.append(_Item(self._line_layer(points, *look), "trail"))
            items.append(_Item(self._line_layer(step, *look, bits), "tip"))
        if settings["route_line"]:
            look = ("route", "#ffffff", 2)
            items.append(_Item(self._line_layer(points[::-1], *look), "route"))
            items.append(_Item(self._line_layer(step, *look, bits), "lead"))
        self._retire()
        self.items = items
        self._add_layers()

    def _line_points(self, track):
        lift = 2.0 if track.level else 0.0
        return [self.projection.xyz(c, h + lift) for c, h in zip(track.coords, track.heights)]

    def _part_layer(self, part, index, extent, settings):
        layer = scene.memory_layer(
            "MultiPolygonZ", self.projection.crs, "route-animation-part-%d" % index
        )
        geometries = []
        for material, triangles in part.triangles.items():
            points = np.concatenate([triangles + self.home, _far_corners(extent)])
            geometries.append((material, scene.triangles_geometry(points, self.projection.up)))
        scene.replace_features(layer, geometries)
        layer.setRenderer3D(scene.mesh_renderer(layer, self.model, settings["color"]))
        return layer

    def _line_layer(self, points, name, color, width, bits=()):
        layer = scene.memory_layer("LineStringZ", self.projection.crs, "route-animation-" + name)
        lines = [scene.line_geometry(p, self.projection.up) for p in (points, *bits)]
        scene.replace_features(layer, [(0, line) for line in lines])
        layer.setRenderer3D(scene.line_renderer(layer, color, width))
        return layer

    def _add_layers(self):
        """Add the layers one by one, to learn which part of the scene belongs to which."""
        self._busy = True
        map_settings = self.canvas.mapSettings()
        mine = {item.layer.id() for item in self.items}
        others = [
            layer
            for layer in map_settings.layers()
            if layer.id() not in mine and not layer.name().startswith("route-animation-")
        ]
        map_settings.setLayers(others)
        for i, item in enumerate(self.items):
            before = self.canvas.scene().children()
            map_settings.setLayers([x.layer for x in self.items[: i + 1]] + others)
            new = [
                child
                for child in self.canvas.scene().children()
                if child not in before and "Chunked" in child.metaObject().className()
            ]
            item.entity, item.pieces = (new[0] if new else None), []
        self._busy = False

    def _layers_changed(self):
        # QGIS replaces the layers of the window when the layer tree changes.
        if not self._busy and self.items:
            self._relink.start()

    def _restore_layers(self):
        if self.canvas is None or not self.items:
            return
        there = {layer.id() for layer in self.canvas.mapSettings().layers()}
        if any(item.layer.id() not in there or item.lost for item in self.items):
            self._add_layers()

    def set_look(self, settings, sun):
        """Terrain, light and sky. Terrain takes time to load, so it stays when it can."""
        look = (*(settings[k] for k in ("terrain", "terrain_layer")), self.projection.up)
        if look == self._look:
            self.set_light(sun)
            return
        self._stop_terrain()
        self._lights_off()
        target = self.canvas.mapSettings()
        scene.apply_look(target, settings, self.projection, sun, True)
        target.setTerrainRenderingEnabled(True)
        self._look, self._light = look, _rounded(sun)

    def set_light(self, sun):
        if self._look is None or _rounded(sun) == self._light:
            return
        self._lights_off()
        target = self.canvas.mapSettings()
        lights, sky = scene.light_settings(sun, True)
        target.setTerrainShadingEnabled(sun is not None)
        target.setLightSources(lights)
        target.setBackgroundColor(sky)
        self._light = _rounded(sun)

    def _lights_off(self):
        """QGIS deletes old lights only later; until then they would shine too."""
        for light in self.canvas.scene().findChildren(QObject):
            if light.metaObject().className() == "Qt3DRender::QDirectionalLight":
                light.parent().setProperty("enabled", False)

    # -- every tick ---------------------------------------------------------------

    def show(self, flight, state):
        """Move everything to where it is now."""
        if self.canvas is None or self.projection is None or self._closing:
            return
        map_settings = self.canvas.mapSettings()
        # Another terrain comes with the next build, which also has the new scale.
        self.set_light(state.sun)
        if state.pose is not None:
            self.canvas.cameraController().setCameraPose(
                self.projection.camera_pose(state.pose, map_settings.origin())
            )
        origin = map_settings.origin()
        origin = np.array([origin.x(), origin.y(), origin.z()])
        mpp = self.meters_per_pixel(state)
        marker = parts = None
        for item in self.items:
            self._find_pieces(item, origin)
            if not item.pieces:
                continue
            if item.kind == "part":
                if marker is None:
                    marker = scene.marker_matrix(flight, state, self.model, self.projection, mpp)
                    parts = self.model.part_matrices(state.seconds)
                self._place(item, marker @ parts[item.part], origin, not state.pilot)
            elif item.kind in ("trail", "route"):
                self._show_line(item, state)
            else:
                self._show_bit(item, state, origin)

    def meters_per_pixel(self, state):
        if state.pose is not None:
            return scene.pose_meters_per_pixel(state.pose, state.coord)
        distance = self.canvas.cameraController().distance() / self.projection.unit
        return distance / (1.5 * camera.REFERENCE_HEIGHT_PX)

    def _find_pieces(self, item, origin):
        """The transforms of a layer appear when QGIS has loaded it."""
        if item.lost:
            item.pieces = []
            if not self._relink.isActive():
                self._relink.start()
            return
        if item.pieces and not any(sip.isdeleted(piece[0]) for piece in item.pieces):
            return
        item.pieces = []
        inside = item.entity.findChildren(QObject)
        meshes = [
            x for x in inside if x.metaObject().className() == "Qt3DRender::QGeometryRenderer"
        ]
        for thing in inside:
            if thing.metaObject().className() != old3d.TRANSFORM:
                continue
            if old3d.Y_UP:
                # The layer has one transform for everything in it.
                if thing.parent() is not item.entity or not meshes:
                    continue
                mesh = meshes[0]
            else:
                mesh = next((m for m in meshes if m.parent() is thing.parent()), None)
            matrix = thing.property("matrix")
            shift = np.array([matrix.column(3).x(), matrix.column(3).y(), matrix.column(3).z()])
            instances = mesh.property("instanceCount") if mesh is not None else 0
            piece = [thing, shift + origin - self.home, mesh, instances]
            item.pieces.append(piece)

    def _place(self, item, matrix, origin, visible):
        for transform, offset, *_ in item.pieces:
            if sip.isdeleted(transform):
                continue
            linear = matrix[:3, :3] if visible else matrix[:3, :3] * 1e-9
            shift = old3d.AXES @ (matrix[:3, 3] - origin + linear @ offset)
            linear = old3d.AXES @ linear @ old3d.AXES.T
            values = [
                *linear[0], shift[0],
                *linear[1], shift[1],
                *linear[2], shift[2],
                0.0, 0.0, 0.0, 1.0,
            ]  # fmt: skip
            transform.setProperty("matrix", QMatrix4x4(*(float(v) for v in values)))

    def _reached(self, state):
        """Number of points of the track that are behind the aircraft."""
        return int(np.searchsorted(self._track.cumulative, state.distance, side="right"))

    def _show_line(self, item, state):
        """Show the first points of a line: those behind the aircraft, or those ahead."""
        points = len(self._track.coords)
        count = self._reached(state)
        if item.kind == "route":
            count = points - count if self._settings["trail"] else points
        for _, _, mesh, instances in item.pieces:
            if mesh is None or sip.isdeleted(mesh):
                continue
            if instances > 1:
                # QGIS 4 draws one instance for each segment and for each joint.
                mesh.setProperty("instanceCount", max(0, count - (points - instances)))
            else:
                # QGIS 3 draws a strip with a neighbour at both ends; 0 would mean "all".
                mesh.setProperty("vertexCount", count + 2 if count > 1 else 1)

    def _show_bit(self, item, state, origin):
        """The bit of a line between the aircraft and the point before or after it."""
        track, i = self._track, self._reached(state)
        i = max(0, i - 1) if item.kind == "tip" else min(i, len(track.coords) - 1)
        lift = 2.0 if track.level else 0.0
        start = self.projection.xyz(track.coords[i], track.heights[i] + lift)
        end = self.projection.xyz(state.coord, state.height + lift)
        # Qt keeps only turn, scale and shift of a matrix, so there may be no shear in it.
        along = end - start
        length = max(1e-6, float(np.linalg.norm(along)))
        along = along / length
        side = np.cross(along, [1.0, 0, 0] if abs(along[0]) < 0.8 else [0, 1.0, 0])
        side /= np.linalg.norm(side)
        matrix = np.eye(4)
        matrix[:3, :3] = np.column_stack([side, along, np.cross(side, along)]) * length / 1000
        matrix[:3, 3] = start
        self._place(item, matrix, origin, item.kind == "tip" or self._settings["trail"])


def _rounded(sun):
    return None if sun is None else (round(sun[0]), round(sun[1]))


def _same_extent(a, b):
    size = max(a.width(), a.height(), 1e-9)
    return QgsRectangle(a).intersects(b) and all(
        abs(x - y) < 0.01 * size
        for x, y in (
            (a.xMinimum(), b.xMinimum()),
            (a.xMaximum(), b.xMaximum()),
            (a.yMinimum(), b.yMinimum()),
            (a.yMaximum(), b.yMaximum()),
        )
    )


def _far_corners(extent):
    """Two triangles too small to see, at opposite corners of the scene."""
    tiny = np.array([[0, 0, 0], [1e-3, 0, 0], [0, 1e-3, 0]])
    x0, x1 = extent.xMinimum() + 1, extent.xMaximum() - 1
    y0, y1 = extent.yMinimum() + 1, extent.yMaximum() - 1
    return np.array([tiny + [x0, y0, REACH_DOWN], tiny + [x1, y1, REACH_UP]])
