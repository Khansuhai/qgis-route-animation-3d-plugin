# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Records one pass of the route, one picture at a time, so the video is always smooth."""

import math

import numpy as np
from qgis._3d import QgsLayoutItem3DMap
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsLayoutExporter,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsRectangle,
)
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QObject, QSize, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage, QPainter

from . import encode, flat, overlays, scene
from .core import camera
from .core.geometry import destination

LAYOUT_DPI = 96
SUN_STEP = 0.25  # degrees that the sun moves before the shadows are made again


def fly_through_crs(project_crs):
    """The CRS to show the route in: the project's, or Web Mercator when it is in degrees."""
    if project_crs.isValid() and not project_crs.isGeographic():
        return project_crs
    return QgsCoordinateReferenceSystem("EPSG:3857")


class FrameSource3D:
    """Pictures of the QGIS 3D scene at any size, through an item of a print layout.

    The layout item waits until the terrain and the map of each picture have loaded.
    """

    def __init__(self, flight, model, size, map_layers, *_):
        self.flight, self.model, self.size = flight, model, size
        settings, track = flight.settings, flight.track
        crs = fly_through_crs(QgsProject.instance().crs())
        middle = track.at(track.total / 2)[0]
        self.projection = scene.Projection(crs, middle, settings["exaggeration"])
        self.scale = min(size) / 1080
        self.layers = []
        if model is not None:
            self.marker = scene.memory_layer("MultiPolygonZ", crs, "route-animation-marker")
            self.layers.append(self.marker)
        if settings["trail"]:
            self.trail = scene.memory_layer("LineStringZ", crs, "route-animation-trail")
            self.layers.append(self.trail)
        if settings["route_line"]:
            self.route = scene.memory_layer("LineStringZ", crs, "route-animation-route")
            self.layers.append(self.route)
        lift = 2.0 if track.level else 0.0
        self.line = [self.projection.xyz(c, h + lift) for c, h in zip(track.coords, track.heights)]
        self.lift = lift
        if settings["route_line"]:
            self._set_line(self.route, self.line, "#ffffff", 3)
        self.map_layers = list(map_layers)
        self.layout = QgsPrintLayout(QgsProject.instance())
        self.layout.initializeDefaults()
        self.layout.renderContext().setDpi(LAYOUT_DPI)
        pixels = Qgis.LayoutUnit.Pixels
        self.layout.pageCollection().page(0).setPageSize(QgsLayoutSize(*size, pixels))
        self.item = QgsLayoutItem3DMap(self.layout)
        self.layout.addLayoutItem(self.item)
        self.item.attemptMove(QgsLayoutPoint(0, 0, pixels))
        self.item.attemptResize(QgsLayoutSize(*size, pixels))
        self.item.setFrameEnabled(False)
        self.item.setBackgroundEnabled(True)
        self._new_scene(flight.state().sun)
        self.exporter = QgsLayoutExporter(self.layout)
        self.free_pose = None
        self.lost = False
        self.used = {layer.id() for layer in map_layers} | {settings["terrain_layer"]}
        QgsProject.instance().aboutToBeCleared.connect(self._let_go)
        QgsProject.instance().layersWillBeRemoved.connect(self._layers_going)

    def _new_scene(self, sun):
        """The item keeps its scene from picture to picture until it gets other settings."""
        self.map_settings = scene.export_settings(
            self.flight.settings,
            self.flight.track,
            self.projection,
            self.layers + self.map_layers,
            sun,
        )
        self.item.setBackgroundColor(scene.light_settings(sun)[1])
        self.item.setMapSettings(self.map_settings)
        self.sun = sun
        self.ground_is_quiet = False

    def _quiet_ground(self):
        """QGIS paints the map on the ground again when any layer changes, which took most of
        the time. Our layers change for each picture and are not on the ground, so nobody
        needs to hear of it. They are still drawn, because that follows another signal."""
        for layer in self.layers:
            try:
                layer.repaintRequested.disconnect()
            except TypeError:
                pass  # nobody was listening
        self.ground_is_quiet = True

    def _layers_going(self, ids):
        if self.used.intersection(ids):
            self._let_go()

    def _let_go(self):
        """The scene must not keep layers that QGIS is about to delete, or it crashes."""
        if not self.lost:
            self.lost = True
            self.map_settings.setLayers([])
            self.map_settings.setTerrainRenderingEnabled(False)

    def _move_sun(self, sun):
        if sun == self.sun:
            return
        if self.flight.settings["shadows"]:
            # QGIS loses the shadows when the lights of a scene change, so it needs a new one.
            if max(abs(a - b) for a, b in zip(sun, self.sun)) >= SUN_STEP:
                self._new_scene(sun)
        else:
            lights, sky = scene.light_settings(sun, live=self.ground_is_quiet)
            self.map_settings.setLightSources(lights)
            self.item.setBackgroundColor(sky)
            self.sun = sun

    def _set_line(self, layer, points, color, width):
        lines = [(0, scene.line_geometry(points, self.projection.up))] if len(points) > 1 else []
        scene.replace_features(layer, lines)
        layer.setRenderer3D(scene.line_renderer(layer, color, max(1.5, width * self.scale)))

    def frame(self, state):
        settings = self.flight.settings
        pose = state.pose or self._overview()
        if self.lost:
            raise encode.EncodeError("A layer of this video was removed.")
        if state.sun is not None:
            self._move_sun(state.sun)
        if self.model is not None:
            matrix = scene.marker_matrix(
                self.flight,
                state,
                self.model,
                self.projection,
                scene.pose_meters_per_pixel(pose, state.coord),
            )
            pieces = {}
            if not state.pilot:
                parts = self.model.part_matrices(state.seconds)
                for part, local in zip(self.model.parts, parts):
                    whole = matrix @ local
                    for material, triangles in part.triangles.items():
                        moved = triangles @ whole[:3, :3].T + whole[:3, 3]
                        pieces.setdefault(material, []).append(moved)
            scene.replace_features(
                self.marker,
                [
                    (material, scene.triangles_geometry(np.concatenate(groups), self.projection.up))
                    for material, groups in pieces.items()
                ],
            )
            self.marker.setRenderer3D(
                scene.mesh_renderer(self.marker, self.model, settings["color"])
            )
        if settings["trail"]:
            # Only one line on each side of the aircraft, or the two would flicker.
            cumulative = self.flight.track.cumulative
            count = int(np.searchsorted(cumulative, state.distance, side="right"))
            here = self.projection.xyz(state.coord, state.height + self.lift)
            self._set_line(self.trail, self.line[:count] + [here], settings["color"], 7)
            if settings["route_line"]:
                self._set_line(self.route, [here] + self.line[count:], "#ffffff", 3)
        # QGIS drops the last picture's meshes only when it gets to its waiting deletions.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.item.setCameraPose(self.projection.camera_pose(pose, self.map_settings.origin()))
        image = self.exporter.renderPageToImage(0)
        if not self.ground_is_quiet:
            self._quiet_ground()
        if image.isNull():
            raise encode.EncodeError("QGIS could not draw the 3D scene.")
        width, height = self.size
        if (image.width(), image.height()) != (width, height):
            image = image.scaled(QSize(width, height))
        return image, self.projection.screen(pose, width, height)

    def _overview(self):
        """A camera that sees the whole route, for a flight that is not followed."""
        if self.free_pose is None:
            track = self.flight.track
            box = QgsRectangle(QgsPointXY(*track.coords[0]), QgsPointXY(*track.coords[0]))
            for lng, lat in track.coords:
                box.combineExtentWith(lng, lat)
            center = box.center()
            wide = destination((center.x(), center.y()), 90, 1)[0] - center.x()
            across = max(
                box.width() / max(1e-12, wide) / (self.size[0] / self.size[1]),
                box.height() * 111320,
                500,
            )
            distance = 0.9 * across / math.tan(math.radians(camera.FIELD_OF_VIEW / 2))
            middle = track.at(track.total / 2)[2]
            zoom = camera.distance_to_zoom(distance, center.y())
            self.free_pose = camera.Pose(center.x(), center.y(), zoom, 50, 0, middle)
        return self.free_pose

    def close(self):
        project = QgsProject.instance()
        project.aboutToBeCleared.disconnect(self._let_go)
        project.layersWillBeRemoved.disconnect(self._layers_going)
        self.layout.removeLayoutItem(self.item)
        self.layers = []


class FrameSource2D:
    """Pictures of the flat map. One large map serves many frames, so names do not jump."""

    def __init__(self, flight, model, size, map_layers, canvas):
        self.flight, self.size, self.canvas = flight, size, canvas
        self.layers = list(map_layers)
        crs = fly_through_crs(QgsProject.instance().crs())
        self.projection = scene.Projection(crs, flight.track.at(0)[0], 1.0)
        self.sprites = flat.Sprites(model, flight.settings["color"]) if model else None
        self.scale = min(size) / 720
        self.map = None  # (image, centre, map units per pixel, pixels)
        self.still = self._still_view()

    def _still_view(self):
        """The map window, or the whole route when that is out of sight."""
        width, height = self.size
        settings = self.canvas.mapSettings()
        route = QgsRectangle()
        route.setNull()
        for coord in self.flight.track.coords:
            route.combineExtentWith(*self.projection.xy(coord))
        if settings.destinationCrs() == self.projection.crs and settings.visibleExtent().intersects(
            route
        ):
            center = settings.visibleExtent().center()
            shown = settings.outputSize()
            per_pixel = settings.mapUnitsPerPixel() * max(
                shown.width() / width, shown.height() / height
            )
            return (center.x(), center.y()), per_pixel, -settings.rotation()
        center = route.center()
        per_pixel = 1.15 * max(route.width() / width, route.height() / height, 1e-9)
        return (center.x(), center.y()), per_pixel, 0.0

    def _view(self, pose):
        if pose is None:
            return flat.FlatCamera(self.projection, *self.still, *self.size)
        # A zoom level fits the same land in the picture at every resolution.
        per_pixel = camera.meters_per_pixel(pose.zoom, pose.lat) * self.projection.unit
        per_pixel *= camera.REFERENCE_HEIGHT_PX / min(self.size)
        turn = pose.bearing + self.projection.north((pose.lng, pose.lat))
        return flat.FlatCamera(
            self.projection,
            self.projection.xy((pose.lng, pose.lat)),
            per_pixel,
            turn,
            *self.size,
        )

    def _background(self, view, moving):
        need = math.hypot(*self.size) / 2 + 2
        if self.map is not None:
            _, center, per_pixel, pixels = self.map
            off = max(abs(center[0] - view.center[0]), abs(center[1] - view.center[1])) / per_pixel
            zoomed = per_pixel / view.map_per_pixel
            if off + need / zoomed <= pixels / 2 and 0.8 < zoomed < 1.25:
                return
        pixels = int(2 * need * (1.7 if moving else 1.0)) + 4
        settings = QgsMapSettings()
        settings.setDestinationCrs(self.projection.crs)
        settings.setTransformContext(QgsProject.instance().transformContext())
        settings.setLayers(self.layers)
        settings.setBackgroundColor(self.canvas.canvasColor())
        settings.setOutputSize(QSize(pixels, pixels))
        settings.setOutputDpi(96 * self.scale)
        half = pixels / 2 * view.map_per_pixel
        x, y = view.center
        settings.setExtent(QgsRectangle(x - half, y - half, x + half, y + half))
        job = QgsMapRendererParallelJob(settings)
        job.start()
        job.waitForFinished()
        self.map = (job.renderedImage(), view.center, view.map_per_pixel, pixels)

    def frame(self, state):
        width, height = self.size
        view = self._view(state.pose)
        self._background(view, state.pose is not None)
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(QColor(self.canvas.canvasColor()))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        picture, center, per_pixel, pixels = self.map
        painter.setTransform(view.background_transform(center, per_pixel, pixels))
        painter.drawImage(0, 0, picture)
        painter.resetTransform()
        flat.tint(painter, width, height, state.sun)
        flat.draw(
            painter,
            self.flight,
            state,
            self.sprites,
            view.to_pixel,
            view.turn(state.coord),
            view.meters_per_pixel,
            self.scale,
        )
        painter.end()
        return image, view.to_pixel

    def close(self):
        self.map = None


class Exporter(QObject):
    """Draws and writes the frames between turns of the event loop, so QGIS stays usable."""

    progress = pyqtSignal(int, int)  # frame, frames
    finished = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, flight, source, encoder, fps, profile, places, credit, parent=None):
        super().__init__(parent)
        self.flight, self.source, self.encoder, self.fps = flight, source, encoder, fps
        self.profile, self.places, self.credit = profile, places, credit
        self.frames = frame_count(flight, fps)
        self.frame = 0
        self.stopped = False
        self.path = ""

    def start(self, path):
        self.path = path
        QTimer.singleShot(0, self._step)

    def stop(self):
        self.stopped = True

    def _step(self):
        if self.stopped:
            self.encoder.abort()
            self._end()
            self.failed.emit("")
            return
        try:
            seconds = self.frame / self.fps
            flight = self.flight
            flight.progress = min(1.0, self.frame / max(1, self.frames - 1))
            flight.seconds = flight.view_seconds = seconds
            state = flight.state(1 / self.fps)
            image, project = self.source.frame(state)
            painter = QPainter(image)
            overlays.draw(
                painter,
                image.width(),
                image.height(),
                flight,
                state,
                project,
                self.profile,
                self.places,
                self.credit,
            )
            painter.end()
            self.encoder.write(image)
            self.frame += 1
            self.progress.emit(self.frame, self.frames)
            if self.frame < self.frames:
                QTimer.singleShot(0, self._step)
                return
            self.encoder.close()
        except (encode.EncodeError, OSError, RuntimeError, ValueError) as error:
            self.encoder.abort()
            self._end()
            self.failed.emit(str(error) or type(error).__name__)
            return
        self._end()
        self.finished.emit(self.path)

    def _end(self):
        self.source.close()
        self.source = None


def camera_places(flight, fps=2):
    """Where the camera is during the flight, to load the ground there first."""
    frames = frame_count(flight, fps)
    out = []
    for frame in range(frames):
        flight.progress = frame / max(1, frames - 1)
        flight.seconds = flight.view_seconds = frame / fps
        pose = flight.state(1 / fps).pose
        if pose is not None:
            out += [camera.eye(pose, share)[0] for share in (1.0, 0.5, 0.0)]
    return out


def frame_count(flight, fps):
    return max(2, int(round(flight.duration * fps)) + 1)
