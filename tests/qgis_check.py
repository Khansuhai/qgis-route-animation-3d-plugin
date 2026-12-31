# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs the plugin in a real QGIS on a made-up valley: qgis --code tests/qgis_check.py

Needs no network and no FFmpeg: map and terrain tiles come from a server in this script.
Prints one line for each check and closes QGIS.
"""

import gc
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import traceback

import numpy as np
from osgeo import gdal, osr
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEvent,
    QEventLoop,
    QIODevice,
    QPoint,
    QRect,
    Qt,
    QTimer,
    QUrl,
)
from qgis.PyQt.QtGui import QColor, QImage
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDockWidget
from qgis.utils import iface

for place in (os.environ.get("ROUTE_ANIMATION_REPO", ""), os.getcwd()):
    if os.path.isdir(os.path.join(place, "route_animation_3d")):
        sys.path.insert(0, place)
        break

FOLDER = tempfile.mkdtemp()
PICTURES = os.environ.get("ROUTE_ANIMATION_PICTURES", FOLDER)
failed = []
PLACES = ("https://127.0.0.1:9/a.glb", "//127.0.0.1/share/a.glb")


def wait(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    loop.exec()


def until(test, seconds=30):
    end = time.time() + seconds
    while time.time() < end and not test():
        wait(30)
    return bool(test())


def check(name, ok):
    print("PASS" if ok else "FAIL", name, flush=True)
    if not ok:
        failed.append(name)


def tile(color):
    image = QImage(256, 256, QImage.Format.Format_RGB32)
    image.fill(QColor(*color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


GROUND_M = 1500
# The second one is the height in the colours of a terrain tile.
TILES = {"map": tile((230, 0, 230)), "heights": tile((128 + GROUND_M // 256, GROUND_M % 256, 0))}


class Tiles(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        # The second parameter is there to see that addresses arrive whole.
        ok = self.path.endswith("?a=1&b=2")
        self.send_response(200 if ok else 404)
        self.end_headers()
        if ok:
            self.wfile.write(TILES[self.path.split("/")[1]])

    def log_message(self, *_):
        pass


def serve_tiles():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tiles)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d/%%s/{z}/{x}/{y}?a=1&b=2" % server.server_address[1]


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = image.constBits()
    data.setsize(image.sizeInBytes())
    rows = np.frombuffer(bytes(data), "u1").reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width() * 4].reshape(image.height(), image.width(), 4).astype(int)


def window_picture(controller):
    canvas = controller.view3d.canvas
    screen = canvas.screen()
    corner = canvas.mapToGlobal(QPoint(0, 0)) - screen.geometry().topLeft()
    area = QRect(corner, canvas.size())
    return screen.grabWindow(0, area.x(), area.y(), area.width(), area.height()).toImage()


def is_map(image):
    """Share of a picture that has the colour of the map tiles."""
    rgb = pixels(image)
    return float(np.mean((rgb[..., 0] > 60) & (rgb[..., 2] > 60) & (rgb[..., 1] < 40)))


def brightness(image):
    """Mean of the lower half, where the ground is."""
    ground = image.copy(0, image.height() // 2, image.width(), image.height() // 2)
    small = ground.scaled(16, 8, transformMode=Qt.TransformationMode.SmoothTransformation)
    spots = [small.pixelColor(x, y).lightness() for x in range(16) for y in range(8)]
    return sum(spots) / len(spots)


def difference(one, other):
    """How much two pictures differ: 0 for the same, 255 at most."""
    spots = [(x, y) for x in range(0, one.width(), 8) for y in range(0, one.height(), 8)]
    pairs = ((one.pixelColor(*spot), other.pixelColor(*spot)) for spot in spots)
    return sum(abs(a.lightness() - b.lightness()) for a, b in pairs) / len(spots)


def off_center(image):
    """How far the middle of the green things is from that of the picture, in heights of it."""
    rgb = pixels(image)
    rows, columns = np.nonzero((rgb[..., 1] > 90) & (rgb[..., 0] < 60) & (rgb[..., 2] < 60))
    if not len(rows):
        return 9.0
    height, width = rgb.shape[:2]
    near = np.abs(columns - width / 2) < height * 0.04  # a line also has far ends
    if not near.any():
        return 9.0
    return float(abs(rows[near].mean() - height / 2) / height)


def windows_3d():
    """The windows that hold a 3D view, docked or not."""
    found = []
    for widget in QApplication.allWidgets():
        if widget.metaObject().className() == "Qgs3DMapCanvasWidget":
            while widget is not None and not isinstance(widget, (QDialog, QDockWidget)):
                widget = widget.parentWidget()
            found.append(widget)
    return found


def raster(name, bands):
    path = os.path.join(FOLDER, name + ".tif")
    rows, columns = bands[0].shape
    kind = gdal.GDT_Float32 if len(bands) == 1 else gdal.GDT_Byte
    out = gdal.GetDriverByName("GTiff").Create(path, columns, rows, len(bands), kind)
    out.SetGeoTransform((500000, 60, 0, 4030000, 0, -60))
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(32643)
    out.SetProjection(crs.ExportToWkt())
    for i, band in enumerate(bands):
        out.GetRasterBand(i + 1).WriteArray(band)
    out = None
    layer = QgsRasterLayer(path, name)
    QgsProject.instance().addMapLayer(layer)
    return layer


def valley():
    y, x = np.mgrid[0:500, 0:500]
    heights = (1000 + 1500 * np.abs(np.sin((x - y * 0.3) / 60)) ** 1.5).astype("f4")
    shade = np.clip(heights / 2500 * 200, 0, 255).astype("u1")
    dem = raster("heights", [heights])
    raster("picture", [shade, 255 - shade // 2, shade // 2])
    QgsProject.instance().setCrs(dem.crs())
    iface.mapCanvas().setExtent(dem.extent())
    return dem


def scene_ready(controller):
    scene = controller.view3d.canvas.scene()

    def ready():
        state = scene.sceneState()
        return int(getattr(state, "value", state)) == 0

    wait(200)
    return until(ready)


def main():
    from route_animation_3d import basemaps, classFactory, export, ground, places, scene
    from route_animation_3d.old3d import LIVE_3D

    dem = valley()
    plugin = classFactory(iface)
    plugin.initGui()
    plugin.show_panel()
    c, panel, canvas = plugin.controller, plugin.panel, iface.mapCanvas()
    c.set(terrain="layer", terrain_layer=dem.id(), aircraft="helicopter")
    check("aircraft brings its speed", c.settings["speed"] == 40)

    # GPX
    path = os.path.join(FOLDER, "a.gpx")
    with open(path, "w", encoding="utf-8") as file:
        points = ((75.05, 36.3), (75.1, 36.3), (75.12, 36.33))
        file.write('<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>')
        for lng, lat in points:
            file.write('<trkpt lat="%f" lon="%f"><ele>3000</ele></trkpt>' % (lat, lng))
        file.write("</trkseg></trk></gpx>")
    panel.open_gpx_file(path)
    check("GPX track with heights", until(lambda: c.track) and max(c.track.heights) == 3000)

    # Flight plan, well inside the test valley
    canvas.setExtent(QgsRectangle(75.1, 36.2, 75.2, 36.3))
    wait(800)
    panel.plan_button.click()
    middle = canvas.viewport().rect().center()
    for dx, dy in ((-120, 60), (0, 0), (110, -40)):
        QTest.mouseClick(
            canvas.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            middle + QPoint(dx, dy),
        )
        wait(400)
    panel.plan_button.click()
    plan = c.settings["plan"]
    check("three clicks make a plan", plan is not None and len(plan["points"]) == 3)
    wait(400)
    check("the plan is the route", c.is_plan(c.route_layer()) and bool(c.track))
    line = QgsGeometry(next(c.route_layer().getFeatures()).geometry())
    heights = [v.z() for v in line.vertices()]
    check("the plan has heights", min(heights) > 900)
    print("heights of the plan:", round(min(heights)), "to", round(max(heights)), flush=True)

    # Play on the map
    c.play()
    wait(700)
    c.pause()
    check("plays on the map", c.flight.progress > 0)

    # Save and open the project
    c.set(view="orbit", profile=True, sun=True)
    before = dict(c.settings)
    file = os.path.join(FOLDER, "p.qgz")
    QgsProject.instance().write(file)
    QgsProject.instance().clear()
    wait(300)
    check("a new project starts empty", not c.track)
    QgsProject.instance().read(file)
    check("the project brings it back", until(lambda: c.track) and c.settings == before)

    # Marker
    for marker in ("arrow", "point", "none", "model"):
        c.set(marker=marker)
        wait(60)
    bad = os.path.join(FOLDER, "bad.glb")
    with open(bad, "wb") as out:
        out.write(b"not a model")
    c.set(aircraft="custom", model_path=bad)
    check("a bad model becomes the drone", c.model is c._built_in_model("drone"))
    c.set(aircraft="plane")

    # Safety
    asked = []
    c.model_asked.connect(asked.append)
    for place in PLACES:
        shared = dict(c.settings, marker="model", aircraft="custom", model_path=place)
        QgsProject.instance().writeEntry("RouteAnimation3D", "settings", json.dumps(shared))
        c._project_read()
    check("a project cannot call a server", tuple(asked) == PLACES)
    c.load_model_anyway(PLACES[1])
    c._project_read()
    check("a model you allowed is not asked again", len(asked) == 2)
    c.set(aircraft="plane", model_path="", layer_id=c.settings["layer_id"])
    manager = QgsApplication.authManager()
    # Otherwise QGIS would put this password over yours in the password store of the system.
    manager.setPasswordHelperEnabled(False)
    manager.setMasterPassword("test", True)
    added, refused = [], []
    basemaps.add_basemap("esri", "SECRET", added.extend, refused.append)
    basemaps.add_basemap("esri", "", added.extend, refused.append)
    check("a map with a key opens", len(added) == 2 and not refused)
    file2 = os.path.join(FOLDER, "keys.qgs")
    QgsProject.instance().write(file2)
    with open(file2, encoding="utf-8") as saved:
        check("the key is not in the project", "SECRET" not in saved.read())
    request = QNetworkRequest(QUrl("https://example.com"))
    manager.updateNetworkRequest(request, QgsSettings().value(basemaps.SETTINGS + "login_esri"))
    sent = [bytes(request.rawHeader(h)) for h in request.rawHeaderList()]
    check("QGIS sends the key itself", any(b"SECRET" in value for value in sent))
    QgsProject.instance().removeMapLayers([layer.id() for layer in added])
    QgsProject.instance().write(file)

    # Python cleans up while an answer is on its way
    answers = []
    places.OVERPASS = "http://127.0.0.1:9/"  # nobody answers there
    for _ in range(20):
        places.download(c.track, 100, answers.append, answers.append)
        gc.collect()
    check("answers survive a clean-up of memory", until(lambda: len(answers) == 20))

    # 3D. QGIS 3.44 crashes when a view goes away while its terrain loads, so each way
    # of closing comes right after the camera has moved.
    closers = (
        ("the button", panel.view_button.click),
        ("the window's own button", lambda: windows_3d()[0].close()),
        ("a new project", QgsProject.instance().clear),
    )
    if not LIVE_3D:
        closers = ()
        c.open_3d()
        check("no 3D window before QGIS 3.36, only a message", not c.view3d.is_open)
    for how, close in closers:
        c.open_3d()
        check("3D view opens", c.view3d.is_open and scene_ready(c))
        for view in ("chase", "birdseye", "left", "right", "front", "orbit", "sweep", "pilot"):
            c.set(view=view)
            c.play()
            wait(150)
            c.pause()
        check("every part is in the scene", all(item.pieces for item in c.view3d.items))
        close()
        wait(500)
        check("3D view closes with " + how, not c.view3d.is_open and not windows_3d())
    QgsProject.instance().read(file)
    check("the project opens again", until(lambda: c.track))
    wait(400)  # the flight plan is drawn a moment later

    # Real map and terrain tiles, in metres that are too long: a second in Web Mercator
    shown = QgsProject.instance().crs()
    QgsProject.instance().setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    address = serve_tiles()
    ground.TILE_URL = scene.TILE_URL = address % "heights"
    for node in QgsProject.instance().layerTreeRoot().findLayers():
        node.setItemVisibilityChecked(False)
    tiles = basemaps._add([basemaps.Tiles("tiles", address % "map", 14, "")])
    wait(200)
    canvas.refresh()
    until(lambda: not canvas.isDrawing())
    canvas.setLayers(tiles)
    until(lambda: not canvas.isDrawing())
    wait(300)
    check("a background map is drawn", is_map(canvas.grab().toImage()) > 0.8)
    panel.open_gpx_file(path)
    wait(600)
    check("the project keeps its metres", QgsProject.instance().crs().authid() == "EPSG:3857")
    c.set(terrain="online", height_mode="ground", above_ground=800.0, color="#00ff00")
    c.set(view="left", profile=False, sun=False, exaggeration=1.0, aircraft="plane")
    check("heights come from tiles", until(lambda: c.track and round(c.track.heights[0]) == 2300))
    c.flight.progress = 0.5
    parts = (("aircraft", "model", False), ("trail", "none", True))
    for stretch in (1.0, 2.0):
        for name, marker, trail in parts:
            c.set(marker=marker, trail=trail, route_line=False, exaggeration=stretch)
            wait(300)
            source = export.FrameSource3D(
                c.flight, c.model if marker == "model" else None, (640, 360), tiles
            )
            image = source.frame(c.flight.state())[0]
            source.close()
            image.save(os.path.join(PICTURES, "saved_%s_%d.png" % (name, stretch)))
            check("saved picture shows the ground", is_map(image) > 0.3)
            check("%s in place in a saved picture, x%d" % (name, stretch), off_center(image) < 0.05)
    # One scene for many pictures, while the sun moves
    c.set(marker="model", trail=True, sun=True, sun_start=15.0, sun_end=17.0, exaggeration=1.0)
    for shadows in (True, False):
        c.set(shadows=shadows)
        images, bright = [], []
        source = export.FrameSource3D(c.flight, c.model, (320, 180), tiles)
        for step in range(5):
            c.flight.progress = 0.3 + 0.01 * step
            images.append(source.frame(c.flight.state())[0])
            bright.append(brightness(images[-1]))
        source.close()
        fresh = export.FrameSource3D(c.flight, c.model, (320, 180), tiles)
        last = brightness(fresh.frame(c.flight.state())[0])
        fresh.close()
        name = "with shadows" if shadows else "without shadows"
        check("the ground is there " + name, is_map(images[-1]) > 0.3)
        steady = max(bright) - min(bright) < 0.08 * max(bright)
        check("the light is steady %s %s" % (name, [round(b) for b in bright]), steady)
        check("the last picture is like a first one, " + name, abs(bright[-1] - last) < 0.03 * last)
    c.set(sun=False, shadows=True)
    c.flight.progress = 0.0
    source = export.FrameSource3D(c.flight, c.model, (320, 180), tiles)
    first, second = (source.frame(c.flight.state())[0] for _ in range(2))
    source.close()
    check("the first picture is seen from the right place", difference(first, second) < 3)
    c.flight.progress = 0.5
    if LIVE_3D:
        c.set(exaggeration=1.0)
        c.open_3d()
        for window in windows_3d():
            window.windowHandle().setFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            window.raise_()
        for stretch in (1.0, 2.0):
            for name, marker, trail in parts:
                c.set(marker=marker, trail=trail, route_line=False, exaggeration=stretch)
                wait(500)
                c.refresh()
                scene_ready(c)
                c.refresh()
                wait(700)
                image = window_picture(c)
                image.save(os.path.join(PICTURES, "live_%s_%d.png" % (name, stretch)))
                check("3D view shows the ground", is_map(image) > 0.3)
                check("%s in place in the 3D view, x%d" % (name, stretch), off_center(image) < 0.05)
        # Saved with the window open, and opened again
        file3 = os.path.join(FOLDER, "open.qgz")
        QgsProject.instance().write(file3)
        QgsProject.instance().read(file3)
        wait(1500)
        check("a project saved with the 3D view opens", until(lambda: c.track))
        check("without the old window", not windows_3d() and not c.view3d.is_open)
        c.open_3d()
        check("and shows it again", c.view3d.is_open and scene_ready(c))
        c.view3d.close()
    QgsProject.instance().read(file)
    until(lambda: c.track)
    QgsProject.instance().setCrs(shown)
    c.set(exaggeration=1.0, trail=True, route_line=True, marker="model")
    wait(400)

    # Files, from a line of one kilometre
    short = QgsVectorLayer("LineString?crs=EPSG:32643", "short", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt("LINESTRING(510000 4015000, 511000 4015000)"))
    short.dataProvider().addFeatures([feature])
    QgsProject.instance().addMapLayer(short)
    c.set(layer_id=short.id())
    until(lambda: c.track and c.track.level, 5)
    check("a line without heights lies on the ground", bool(c.track) and c.track.level)
    ended = []
    c.export_ended.connect(lambda path, problem: ended.append((path, problem)))
    c.set(speed=1000.0, resolution="180p", fps=24, title="Test", view="chase")
    kinds = (("avi", "wide", "3d"), ("avi", "vertical", "2d"), ("pptx", "square", "2d"))
    for i, (kind, shape, view) in enumerate(kinds):
        c.set(format=kind, shape=shape, video_view=view)
        target = os.path.join(FOLDER, "v%d.%s" % (i, kind))
        ended.clear()
        c.start_export(target)
        until(lambda: ended, 240)
        name = "saves %s, %s, %s" % (kind, shape, view)
        check(name, ended == [(target, "")] and os.path.getsize(target) > 10000)
    c.set(format="avi", video_view="3d")
    ended.clear()
    target = os.path.join(FOLDER, "stopped.avi")
    c.start_export(target)
    wait(500)
    c.stop_export()
    until(lambda: ended, 10)
    check("stop leaves no file", ended == [("", "")] and not os.path.exists(target))

    c.clear_plan()
    wait(300)
    check("clear removes the plan", c.plan_layer() is None)
    plugin.unload()
    wait(200)
    check("unloads", True)


def unexpected(kind, value, trace):
    """An error in a slot does not stop the script, so it has to be counted here."""
    traceback.print_exception(kind, value, trace)
    failed.append("%s: %s" % (kind.__name__, value))


def run():
    sys.excepthook = unexpected
    try:
        main()
    except Exception:
        traceback.print_exc()
        failed.append("stopped by an error")
    print("FAILED: " + ", ".join(failed) if failed else "ALL PASSED", flush=True)
    QgsProject.instance().setDirty(False)
    os._exit(1 if failed else 0)


QTimer.singleShot(1500, run)
