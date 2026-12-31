# SPDX-FileCopyrightText: 2026 Suhail Khan
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs the plugin in a real QGIS on a made-up valley: qgis --code tests/qgis_check.py

Needs no network and no FFmpeg. Prints one line for each check and closes QGIS.
"""

import gc
import json
import os
import sys
import tempfile
import time
import traceback

import numpy as np
from osgeo import gdal, osr
from qgis.core import (
    QgsApplication,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QEventLoop, QPoint, Qt, QTimer, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QDialog, QDockWidget
from qgis.utils import iface

for place in (os.environ.get("ROUTE_ANIMATION_REPO", ""), os.getcwd()):
    if os.path.isdir(os.path.join(place, "route_animation_3d")):
        sys.path.insert(0, place)
        break

FOLDER = tempfile.mkdtemp()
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
    from route_animation_3d import basemaps, classFactory, places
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
