# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keeps the route, the settings, the clock and the views together. Has no widgets."""

import json
import math
import os

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsGeometry,
    QgsLineString,
    QgsNetworkAccessManager,
    QgsPoint,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QElapsedTimer, QObject, Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from . import basemaps, canvas2d, encode, export, flat, old3d, overlays, places, scene
from .core import flightplan, models, settings
from .core.flight import Flight
from .core.geometry import cumulative_distances
from .core.track import Track, absolute_track, ground_points, ground_track
from .ground import TILE_CREDIT, Ground
from .replies import when_done
from .view3d import View3D

SCOPE = "RouteAnimation3D"
MODELS_KEY = "route_animation_3d/models"
PLAN_PROPERTY = "route_animation_3d/plan"
PLAN_NAME = "Flight plan"
MODEL_FOLDER = os.path.join(os.path.dirname(__file__), "models")
WGS84 = "EPSG:4326"
PLAY_MS, REST_MS = 15, 200

ROUTE_KEYS = {
    "layer_id",
    "corner",
    "height_mode",
    "above_ground",
    "z_scale",
    "z_offset",
    "terrain",
    "terrain_layer",
}
PLAN_KEYS = {"plan", "terrain", "terrain_layer"}
MODEL_KEYS = {"marker", "aircraft", "model_path"}
SCENE_KEYS = {"color", "trail", "route_line", "exaggeration", "marker"}
PLACE_KEYS = {"places", "places_layer", "places_field", "places_reach"}


def is_line_layer(layer):
    return (
        isinstance(layer, QgsVectorLayer)
        and layer.isValid()
        and layer.geometryType() == QgsWkbTypes.GeometryType.LineGeometry
    )


def _on_the_ground(heights, ground):
    """A walk or a drive: GPS heights within 60 m of the ground. A marker drawn at those
    heights would keep sinking into the terrain."""
    off = sorted(abs(h - g) for h, g in zip(heights, ground) if g is not None)
    return bool(off) and off[len(off) // 2] < 60


def is_remote(path):
    """A web link, or a Windows share such as \\\\server\\folder."""
    return path.lower().startswith(("https://", "http://")) or path.replace("/", "\\").startswith(
        "\\\\"
    )


def read_model(path):
    if not os.path.isfile(path) or os.path.getsize(path) > models.MAX_BYTES:
        raise OSError("Not a file, or too large.")
    with open(path, "rb") as file:
        return file.read()


class Controller(QObject):
    settings_changed = pyqtSignal()
    track_changed = pyqtSignal()
    ticked = pyqtSignal(object)
    playing_changed = pyqtSignal(bool)
    view3d_changed = pyqtSignal(bool)
    model_asked = pyqtSignal(str)  # a project wants a model from a server
    message = pyqtSignal(str, bool)  # text, is a problem
    export_progress = pyqtSignal(int, int)
    export_ended = pyqtSignal(str, str)  # path, problem

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.settings = settings.normalize({})
        self.track = Track([], [])
        self.flight = Flight(self.track, self.settings)
        self.playing = False
        self.model = None
        self.sprites = None
        self.profile = None
        self.places = []
        self.exporter = None
        self.heights_missing = False
        self._built_in = {}
        self._watched = None
        self._projection = None
        self._model_request = 0
        self.ground = Ground(self)
        self.plan_ground = Ground(self)
        self.place_ground = Ground(self)
        self.camera_ground = Ground(self)
        self.item = canvas2d.FlightItem(self.canvas)
        self.view3d = View3D(iface, self)
        self.view3d.closed.connect(lambda: self.view3d_changed.emit(False))
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self._route_timer = self._later(150, self._load_route)
        self._plan_timer = self._later(120, self._draw_plan)
        self._scene_timer = self._later(120, self._build_scene)
        project = QgsProject.instance()
        project.readProject.connect(self._project_read)
        project.writeProject.connect(self._project_write)
        project.cleared.connect(self._project_cleared)
        project.crsChanged.connect(self._crs_changed)
        project.layersWillBeRemoved.connect(self._layers_removed)

    def _later(self, milliseconds, call):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(milliseconds)
        timer.timeout.connect(call)
        return timer

    def start(self):
        """Begin to draw. Called when the panel opens."""
        if not self.clock.isValid():
            self._project_read()
            self.clock.start()
            self.timer.start(REST_MS)

    def shut_down(self):
        self.stop_export()
        self.timer.stop()
        for ground in (self.ground, self.plan_ground, self.place_ground, self.camera_ground):
            ground.cancel()
        self._watch(None)
        project = QgsProject.instance()
        project.readProject.disconnect(self._project_read)
        project.writeProject.disconnect(self._project_write)
        project.cleared.disconnect(self._project_cleared)
        project.crsChanged.disconnect(self._crs_changed)
        project.layersWillBeRemoved.disconnect(self._layers_removed)
        self.view3d.close()
        scene.forget_online_heights()
        self.canvas.scene().removeItem(self.item)

    # -- settings -----------------------------------------------------------------

    def set(self, **changes):
        """Change settings and redo only what depends on them."""
        old = self.settings
        merged = {**old, **changes}
        if is_remote(changes.get("model_path", "").strip()):
            self.allow_model(changes["model_path"])
        if {"aircraft", "marker"} & set(changes) and "speed" not in changes:
            # An aircraft brings its own speed, unless the user has picked one.
            speed = flightplan.AIRCRAFT_SPEED_MPS.get(merged["aircraft"])
            if merged["marker"] == "model" and speed and not merged["speed_manual"]:
                merged["speed"] = speed
        self.settings = settings.normalize(merged)
        changed = {k for k in self.settings if self.settings[k] != old[k]}
        if not changed:
            return
        QgsProject.instance().setDirty(True)
        self.flight.update(self.settings)
        if "progress" in changed:
            self.flight.progress = self.settings["progress"]
        if changed & PLAN_KEYS and self.settings["plan"]:
            self._plan_timer.start()
        if changed & ROUTE_KEYS:
            self._route_timer.start()
        if changed & MODEL_KEYS:
            self._load_model()
        if changed & {"color"}:
            self._paint_sprites()
        if changed & SCENE_KEYS:
            self._scene_timer.start()
        if changed & PLACE_KEYS:
            self._load_places()
        self.settings_changed.emit()
        self.refresh()

    def _project_read(self, *_):
        text, _ = QgsProject.instance().readEntry(SCOPE, "settings", "")
        try:
            saved = json.loads(text) if text else {}
        except ValueError:
            saved = {}
        self.pause()
        self.settings = settings.normalize(saved)
        self.flight.update(self.settings, ease=False)
        self.flight.progress = self.settings["progress"]
        if self.settings["plan"]:
            self._plan_timer.start()
        self._load_model()
        self._route_timer.start()
        self.view3d.forget_saved()
        self.settings_changed.emit()

    def _project_write(self, *_):
        saved = dict(self.settings, progress=self.flight.progress)
        if saved == settings.DEFAULTS:
            return
        QgsProject.instance().writeEntry(SCOPE, "settings", json.dumps(saved))

    def _project_cleared(self):
        self.stop_export()
        self.view3d.close()
        self._project_read()

    def _crs_changed(self):
        self._projection = None
        self._scene_timer.start()

    def _layers_removed(self, ids):
        changes = {}
        if self.settings["layer_id"] in ids:
            changes["layer_id"] = ""
            plan = self.plan_layer()
            if plan is not None and plan.id() == self.settings["layer_id"]:
                changes["plan"] = None
        if self.settings["places_layer"] in ids:
            changes["places_layer"] = ""
        if self.settings["terrain_layer"] in ids:
            changes["terrain_layer"] = ""
        if changes:
            self.set(**changes)

    # -- route --------------------------------------------------------------------

    def _watch(self, layer):
        """Follow edits of the route layer."""
        if self._watched is not None:
            try:
                self._watched.dataChanged.disconnect(self._route_timer.start)
                self._watched.editingStopped.disconnect(self._route_timer.start)
                self._watched.selectionChanged.disconnect(self._selection_changed)
            except (RuntimeError, TypeError):
                pass  # the layer was deleted
        self._watched = layer
        if layer is not None:
            layer.dataChanged.connect(self._route_timer.start)
            layer.editingStopped.connect(self._route_timer.start)
            layer.selectionChanged.connect(self._selection_changed)

    def _selection_changed(self, *_):
        self._route_timer.start()

    @staticmethod
    def read_line(layer):
        """(coords, heights, has heights) of the selected line, or of the first one."""
        transform = QgsCoordinateTransform(
            layer.crs(), QgsCoordinateReferenceSystem(WGS84), QgsProject.instance()
        )
        selected = layer.selectedFeatures() if layer.selectedFeatureCount() else ()
        for features in (selected, layer.getFeatures()):
            for feature in features:
                geometry = feature.geometry()
                if geometry.isEmpty():
                    continue
                coords, heights = [], []
                for vertex in geometry.vertices():
                    try:
                        point = transform.transform(vertex.x(), vertex.y())
                    except QgsCsException:
                        continue
                    if not (math.isfinite(point.x()) and math.isfinite(point.y())):
                        continue
                    z = vertex.z() if vertex.is3D() else 0.0
                    coords.append((point.x(), point.y()))
                    heights.append(z if math.isfinite(z) else 0.0)
                if len(coords) > 1 and cumulative_distances(coords)[-1] > 0:
                    return flightplan.unwrap(coords), heights, any(heights)
        return [], [], False

    def route_layer(self):
        layer = QgsProject.instance().mapLayer(self.settings["layer_id"])
        return layer if is_line_layer(layer) else None

    def _load_route(self):
        self._route_timer.stop()
        layer = self.route_layer()
        if layer is not self._watched:
            self._watch(layer)
        self.ground.cancel()
        coords, heights, has_heights = self.read_line(layer) if layer else ([], [], False)
        if not coords:
            self._set_track(Track([], []))
            return
        s = self.settings
        mode = s["height_mode"]
        absolute = None
        if has_heights and mode != "ground":
            # A flight plan has its heights worked out already.
            scale, offset = (1, 0) if self.is_plan(layer) else (s["z_scale"], s["z_offset"])
            absolute = absolute_track(coords, heights, s["corner"], scale, offset)
            if mode == "z" or self.is_plan(layer):
                self.heights_missing = False
                self._set_track(absolute)
                return
        coords, line_heights = ground_points(coords, heights, s["corner"])

        def done(ground):
            self.heights_missing = all(g is None for g in ground)
            if absolute and not _on_the_ground(line_heights, ground):
                self.heights_missing = False
                self._set_track(absolute)
            else:
                self._set_track(ground_track(coords, ground, s["above_ground"]))

        self.ground.heights(coords, s, done)

    def _ground_at(self, lng, lat):
        if not self.view3d.is_open and self.exporter is None:
            return None  # the flat map has no mountains
        return self.camera_ground.at(lng, lat, self.settings)

    def _set_track(self, track):
        self.track = track
        self.flight.track = track
        self.flight.ground_at = self._ground_at
        self.flight.ease.cancel()
        self._projection = None
        self.profile = overlays.Profile(track) if track else None
        if not track:
            self.pause()
        self._load_places()
        self._build_scene()
        self.track_changed.emit()
        self.refresh()

    def zoom_to_route(self):
        layer = self.route_layer()
        if layer is not None and self.track:
            transform = QgsCoordinateTransform(
                layer.crs(),
                self.canvas.mapSettings().destinationCrs(),
                QgsProject.instance(),
            )
            box = transform.transformBoundingBox(layer.extent())
            box.scale(1.2)
            self.canvas.setExtent(box)
            self.canvas.refresh()

    # -- flight plan --------------------------------------------------------------

    @staticmethod
    def is_plan(layer):
        return bool(layer is not None and layer.customProperty(PLAN_PROPERTY))

    def plan_layer(self):
        layers = QgsProject.instance().mapLayers().values()
        return next((x for x in layers if is_line_layer(x) and self.is_plan(x)), None)

    def add_plan_point(self, lng, lat):
        """Add a click. Returns False for a double click or a full plan."""
        plan = self.settings["plan"] or flightplan.normalize_plan({"points": [(lng, lat)]})
        points = list(plan["points"]) if self.settings["plan"] else []
        if len(points) >= flightplan.MAX_POINTS:
            return False
        if points and flightplan.haversine(points[-1], (lng, lat)) < flightplan.MIN_POINT_GAP_M:
            return False
        self.set(plan={**plan, "points": points + [(lng, lat)]})
        return True

    def undo_plan_point(self):
        plan = self.settings["plan"]
        if plan:
            points = plan["points"][:-1]
            self.set(plan={**plan, "points": points} if points else None)
            if not points:
                self.clear_plan()

    def change_plan(self, **options):
        if self.settings["plan"]:
            self.set(plan={**self.settings["plan"], **options})

    def clear_plan(self):
        layer = self.plan_layer()
        self.plan_ground.cancel()
        self.set(plan=None)
        if layer is not None:
            QgsProject.instance().removeMapLayer(layer.id())

    def _draw_plan(self):
        """Work out the heights of the plan and put it on its layer."""
        plan = self.settings["plan"]
        if not plan:
            return
        path = flightplan.plan_path(plan)
        if len(path) < 2:
            layer = self.plan_layer()
            if layer is not None:
                scene.replace_features(layer, [])
                self._route_timer.start()
            return

        def done(ground):
            heights = flightplan.plan_heights(path, ground, plan)
            self._write_plan([QgsPoint(x, y, z) for (x, y), z in zip(path, heights)])

        self.plan_ground.heights(path, self.settings, done)

    def _write_plan(self, points):
        layer = self.plan_layer()
        new = layer is None
        if new:
            layer = QgsVectorLayer("LineStringZ?crs=" + WGS84, PLAN_NAME, "memory")
            layer.setCustomProperty(PLAN_PROPERTY, True)
            # QGIS need not ask to save it: the plan itself is kept in the project.
            layer.setCustomProperty("skipMemoryLayersCheck", 1)
            symbol = layer.renderer().symbol()
            symbol.setColor(QColor("#f97316"))
            symbol.setWidth(0.8)
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry(QgsLineString(points)))
        layer.dataProvider().truncate()
        layer.dataProvider().addFeatures([feature])
        layer.updateExtents()
        if new:
            QgsProject.instance().addMapLayer(layer)
        layer.triggerRepaint()
        if self.settings["layer_id"] != layer.id():
            self.set(layer_id=layer.id())
        self._route_timer.start()

    # -- marker -------------------------------------------------------------------

    def _built_in_model(self, kind):
        if kind not in self._built_in:
            if kind == "arrow":
                model = models.arrow_model()
            elif kind == "point":
                model = models.ball_model()
            else:
                with open(os.path.join(MODEL_FOLDER, kind + ".glb"), "rb") as file:
                    model = models.load_gltf(file.read())
            self._built_in[kind] = model
        return self._built_in[kind]

    def _load_model(self):
        s = self.settings
        self._model_request += 1
        if s["marker"] == "none":
            self._set_model(None)
        elif s["marker"] != "model":
            self._set_model(self._built_in_model(s["marker"]))
        elif s["aircraft"] != "custom":
            self._set_model(self._built_in_model(s["aircraft"]))
        else:
            # The drone flies until the file is there, and stays when it is not usable.
            self._set_model(self._built_in_model("drone"))
            if s["model_path"].strip():
                self._load_custom(s["model_path"].strip(), self._model_request)

    def allow_model(self, path):
        """The user wants this model, so its server may be contacted, now and later."""
        path = path.strip()
        known = [p for p in QgsSettings().value(MODELS_KEY, [], list) if p != path]
        QgsSettings().setValue(MODELS_KEY, [path, *known][:50])

    def load_model_anyway(self, path):
        self.allow_model(path)
        self._load_model()

    def _load_custom(self, path, request):
        if is_remote(path) and path not in QgsSettings().value(MODELS_KEY, [], list):
            # A project from somebody else must not make this computer call a server.
            self.model_asked.emit(path)
            return
        if path.lower().startswith("http://"):
            self.message.emit(self.tr("Use a link that starts with https://."), True)
            return
        if path.lower().startswith("https://"):
            query = QNetworkRequest(QUrl(path))
            query.setAttribute(
                QNetworkRequest.Attribute.RedirectPolicyAttribute,
                QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
            )
            reply = QgsNetworkAccessManager.instance().get(query)
            reply.downloadProgress.connect(
                lambda got, _total: reply.abort() if got > models.MAX_BYTES else None
            )

            def finish():
                data, error = bytes(reply.readAll()), reply.error()
                reply.deleteLater()
                if request != self._model_request:
                    return
                if error != QNetworkReply.NetworkError.NoError:
                    self.message.emit(
                        self.tr("The model could not be downloaded. The drone is shown instead."),
                        True,
                    )
                    return
                self._use_custom(data, None)

            when_done(reply, finish)
            return
        folder = os.path.dirname(os.path.abspath(path))

        def side_file(uri):
            # Only files next to the model, never a path that leads elsewhere.
            name = os.path.basename(QUrl.fromPercentEncoding(uri.encode("utf-8")))
            return read_model(os.path.join(folder, name))

        try:
            data = read_model(path)
        except OSError:
            self.message.emit(
                self.tr("The model file cannot be opened. The drone is shown instead."), True
            )
            return
        self._use_custom(data, side_file)

    def _use_custom(self, data, side_file):
        try:
            self._set_model(models.load_gltf(data, side_file))
        except (models.ModelError, OSError) as error:
            self.message.emit(str(error) + " " + self.tr("The drone is shown instead."), True)

    def _set_model(self, model):
        self.model = model
        self._paint_sprites()
        self._scene_timer.start()
        self.refresh()

    def _paint_sprites(self):
        show = self.model is not None and self.settings["marker"] == "model"
        self.sprites = flat.Sprites(self.model, self.settings["color"]) if show else None

    # -- places -------------------------------------------------------------------

    def _load_places(self):
        self.place_ground.cancel()
        self.places = []
        if not self.settings["places"] or not self.track:
            return
        found = places.from_layer(self.settings, self.track)
        if not found:
            return

        def done(heights):
            self.places = places.with_heights(found, heights, min(self.track.heights))
            self.refresh()

        self.place_ground.heights([p.coord for p in found], self.settings, done)

    def download_places(self):
        if not self.track:
            self.message.emit(self.tr("Choose a route first."), True)
            return
        self.message.emit(self.tr("Asking OpenStreetMap for names along the route…"), False)

        def done(layer):
            QgsProject.instance().addMapLayer(layer)
            self.set(places=True, places_layer=layer.id(), places_field="name")
            count = layer.featureCount()
            self.message.emit(self.tr("Added %d places.") % count, False)

        places.download(
            self.track,
            self.settings["places_reach"],
            done,
            lambda text: self.message.emit(text, True),
        )

    # -- playing ------------------------------------------------------------------

    def play(self):
        if not self.track or self.exporter is not None:
            return
        if self.flight.progress >= 1:
            self.flight.progress = 0.0
        self.playing = True
        self.clock.restart()
        self.timer.start(PLAY_MS)
        self.playing_changed.emit(True)

    def pause(self):
        if self.playing:
            self.playing = False
            self.timer.start(REST_MS)
            self.settings["progress"] = self.flight.progress
            self.playing_changed.emit(False)

    def seek(self, progress):
        self.flight.progress = max(0.0, min(1.0, progress))
        self.settings["progress"] = self.flight.progress
        self.refresh()

    def _tick(self):
        seconds = min(0.25, self.clock.restart() / 1000)
        if self.exporter is not None:
            return
        if self.playing and not self.flight.advance(seconds):
            self.pause()
        self._show(seconds)

    def refresh(self):
        if self.clock.isValid() and self.exporter is None:
            self._show(0.0)

    def projection(self):
        """Projection of the 2D map."""
        if self._projection is None and self.track:
            crs = self.canvas.mapSettings().destinationCrs()
            self._projection = scene.Projection(crs, self.track.at(0)[0], 1.0)
        return self._projection

    def _show(self, seconds):
        if not self.track:
            if self.item.scene_data is not None:
                self.item.clear()
            return
        in_3d = self.view3d.is_open
        state = self.flight.state(seconds, -self.canvas.rotation())
        projection = self.projection()
        if not in_3d and self.playing:
            canvas2d.follow(self.canvas, state.pose, projection)
        # The map window shows no cockpit, so the marker stays in the pilot view.
        self.item.show_state(
            self.flight,
            state._replace(pilot=False),
            self.sprites,
            projection,
            self.profile if self.settings["profile"] else None,
            self.places if self.settings["places"] else (),
        )
        if in_3d:
            self.view3d.show(self.flight, state)
        self.ticked.emit(state)

    # -- 3D -----------------------------------------------------------------------

    def project_in_degrees(self):
        crs = QgsProject.instance().crs()
        return not crs.isValid() or crs.isGeographic()

    def open_3d(self):
        if not self.track:
            self.message.emit(self.tr("Choose a route first."), True)
            return
        if not old3d.LIVE_3D:
            self.message.emit(
                self.tr(
                    "Your QGIS cannot give a plugin a 3D window; QGIS 3.36 and newer can. "
                    "Saving a 3D video works here too."
                ),
                True,
            )
            return
        if not self.view3d.open():
            self.message.emit(self.tr("QGIS could not open a 3D view."), True)
            return
        self._build_scene()
        self.view3d_changed.emit(True)
        self.refresh()

    def _build_scene(self):
        if self.view3d.is_open and self.track:
            self.view3d.build(self.flight, self.model)

    # -- video --------------------------------------------------------------------

    def video_size(self):
        screen = (self.canvas.width(), self.canvas.height())
        if self.settings["video_view"] == "3d" and self.view3d.is_open:
            window = self.view3d.canvas
            screen = (window.width(), window.height())
        return settings.video_size(self.settings["resolution"], self.settings["shape"], screen)

    def credit_line(self):
        out = basemaps.credits(self.canvas.layers())
        if self.settings["terrain"] == "online" and self.settings["video_view"] == "3d":
            out.append(TILE_CREDIT)
        if self.settings["credit"].strip():
            out.append(self.settings["credit"].strip())
        return " | ".join(out)

    def export_problem(self):
        """Why the video cannot be made now, or an empty text."""
        if not self.track:
            return self.tr("Choose a line layer with length first.")
        if any(basemaps.is_google(layer) for layer in self.canvas.layers()):
            return self.tr(
                "Google does not allow its map in videos like this one. Hide the Google layer "
                "and show another background map, then save again."
            )
        if self.settings["format"] == "mp4" and not encode.find_ffmpeg():
            return self.tr(
                "MP4 needs FFmpeg, which is not on this computer yet. Get it, or choose AVI, "
                "which needs nothing."
            )
        return ""

    def start_export(self, path):
        """Record one pass. Returns False when it could not start."""
        problem = self.export_problem()
        if problem or self.exporter is not None:
            self.export_ended.emit("", problem)
            return False
        self.pause()
        s = settings.normalize(dict(self.settings, loop=False, progress=0.0))
        flight = Flight(self.track, s)
        flight.map_bearing = -self.canvas.rotation()
        in_3d = s["video_view"] == "3d"
        if in_3d:
            flight.ground_at = lambda lng, lat: self.camera_ground.at(lng, lat, s)
        size = self.video_size()
        kind = export.FrameSource3D if in_3d else export.FrameSource2D
        encoder = None
        try:
            encoder = encode.create(s["format"], path, *size, s["fps"], s["title"])
            source = kind(flight, self.model if s["marker"] != "none" else None, size,
                          self.canvas.layers(), self.canvas)  # fmt: skip
        except (encode.EncodeError, OSError, RuntimeError) as error:
            if encoder is not None:
                encoder.abort()
            self.export_ended.emit("", str(error))
            return False
        self.exporter = export.Exporter(
            flight,
            source,
            encoder,
            s["fps"],
            self.profile if s["profile"] else None,
            self.places if s["places"] else (),
            self.credit_line(),
            self,
        )
        self.exporter.progress.connect(self.export_progress)
        self.exporter.finished.connect(lambda done: self._export_over(done, ""))
        self.exporter.failed.connect(lambda text: self._export_over("", text))
        ways = export.camera_places(flight) if in_3d else []
        flight.steeper = 0.0
        self.camera_ground.prepare(ways, s, lambda: self.exporter and self.exporter.start(path))
        return True

    def stop_export(self):
        if self.exporter is not None:
            self.exporter.stop()

    def _export_over(self, path, problem):
        self.exporter = None
        self.clock.restart()
        self.export_ended.emit(path, problem)
        self.refresh()
