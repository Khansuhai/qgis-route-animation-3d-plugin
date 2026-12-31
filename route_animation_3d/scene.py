# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Turns a flight into things QGIS can draw in 3D."""

import math

import numpy as np
from qgis._3d import (
    Qgs3DMapSettings,
    Qgs3DTypes,
    QgsCameraPose,
    QgsDirectionalLightSettings,
    QgsLine3DSymbol,
    QgsPhongMaterialSettings,
    QgsPolygon3DSymbol,
    QgsRuleBased3DRenderer,
    QgsSimpleLineMaterialSettings,
    QgsVectorLayer3DRenderer,
    QgsVectorLayer3DTilingSettings,
)
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsLineString,
    QgsNullSymbolRenderer,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVector3D,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor

from . import old3d
from .basemaps import tile_source
from .core import camera
from .core.geometry import destination
from .core.models import BODY, triangles_wkb
from .core.sun import light_direction, sunlight
from .ground import TILE_URL

DEFAULT_SKY = (168, 205, 240)
TERRAIN_ZOOM = 14  # the finest tiles, with pixels of about 8 m
# Points along the side of a piece of terrain. With 32, pieces of different detail met in steps.
TERRAIN_GRID = 64
VIEW_MARGIN_M = 25000.0  # land shown around the route


class Projection:
    """Longitude, latitude and height to the coordinates of the 3D scene."""

    def __init__(self, crs, middle, exaggeration):
        self.crs = crs
        self.transform = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem("EPSG:4326"), crs, QgsProject.instance()
        )
        east = self.xy(destination(middle, 90, 100))
        west = self.xy(destination(middle, 270, 100))
        # Map units for a metre: about 1.2 in Web Mercator at 34 degrees north.
        self.unit = max(1e-9, math.hypot(east[0] - west[0], east[1] - west[1]) / 200)
        self.up = self.unit * exaggeration

    def xy(self, coord):
        point = self.transform.transform(QgsPointXY((coord[0] + 180) % 360 - 180, coord[1]))
        return point.x(), point.y()

    def xyz(self, coord, height):
        x, y = self.xy(coord)
        return np.array([x, y, height * self.up])

    def north(self, coord):
        """Bearing of true north on the map, in degrees."""
        x0, y0 = self.xy(coord)
        x1, y1 = self.xy(destination(coord, 0, 50))
        return math.degrees(math.atan2(x1 - x0, y1 - y0))

    def camera_pose(self, pose, origin):
        """A camera pose for QGIS, whose headings run the other way round."""
        x, y, z = self.xyz((pose.lng, pose.lat), pose.altitude)
        out = QgsCameraPose()
        out.setCenterPoint(old3d.vector(x - origin.x(), y - origin.y(), z - origin.z()))
        out.setDistanceFromCenterPoint(camera.zoom_to_distance(pose.zoom, pose.lat) * self.unit)
        out.setPitchAngle(pose.pitch)
        out.setHeadingAngle(-(pose.bearing + self.north((pose.lng, pose.lat))))
        return out

    def screen(self, pose, width, height):
        """Function from (coord, height) to a pixel, or None behind the camera."""
        forward, right, up = camera.camera_axes(
            pose.pitch, pose.bearing + self.north((pose.lng, pose.lat))
        )
        distance = camera.zoom_to_distance(pose.zoom, pose.lat) * self.unit
        eye = self.xyz((pose.lng, pose.lat), pose.altitude) - forward * distance
        focal = height / 2 / math.tan(math.radians(camera.FIELD_OF_VIEW / 2))

        def project(coord, above_sea):
            offset = self.xyz(coord, above_sea) - eye
            depth = float(offset @ forward)
            if depth <= distance * 0.02:
                return None
            return (
                width / 2 + float(offset @ right) / depth * focal,
                height / 2 - float(offset @ up) / depth * focal,
            )

        return project


def _tiling():
    # One piece for the whole layer: it moves as one and is never cut in two.
    tiling = QgsVectorLayer3DTilingSettings()
    tiling.setZoomLevelsCount(1)
    return tiling


def _material(color, opacity):
    red, green, blue = color.red(), color.green(), color.blue()
    out = QgsPhongMaterialSettings()
    out.setAmbient(QColor(int(red * 0.42), int(green * 0.42), int(blue * 0.42)))
    out.setDiffuse(QColor(int(red * 0.75), int(green * 0.75), int(blue * 0.75)))
    out.setSpecular(QColor(50, 50, 50))
    out.setShininess(20)
    out.setOpacity(opacity)
    return out


def mesh_renderer(layer, model, color):
    """Draws the triangles of each material in its colour."""
    root = QgsRuleBased3DRenderer.Rule(None)
    for i, material in enumerate(model.materials):
        shown = QColor(color if material.name == BODY else material.color)
        symbol = QgsPolygon3DSymbol()
        symbol.setMaterialSettings(_material(shown, material.opacity))
        # Otherwise some versions add the height of the ground.
        symbol.setAltitudeClamping(Qgis.AltitudeClamping.Absolute)
        symbol.setCullingMode(Qgs3DTypes.CullingMode.NoCulling)
        root.appendChild(QgsRuleBased3DRenderer.Rule(symbol, '"material"=%d' % i))
    renderer = QgsRuleBased3DRenderer(root)
    renderer.setLayer(layer)
    renderer.setTilingSettings(_tiling())
    return renderer


def line_renderer(layer, color, width):
    symbol = QgsLine3DSymbol()
    symbol.setRenderAsSimpleLines(True)
    symbol.setWidth(width)
    symbol.setAltitudeClamping(Qgis.AltitudeClamping.Absolute)
    material = QgsSimpleLineMaterialSettings()
    material.setAmbient(QColor(color))
    symbol.setMaterialSettings(material)
    renderer = QgsVectorLayer3DRenderer(symbol)
    renderer.setLayer(layer)
    renderer.setTilingSettings(_tiling())
    return renderer


def memory_layer(kind, crs, name):
    layer = QgsVectorLayer(kind + "?field=material:integer", name, "memory")
    layer.setCrs(crs)
    # Drawn in 3D only, or QGIS also paints it flat on the ground.
    layer.setRenderer(QgsNullSymbolRenderer())
    return layer


def replace_features(layer, geometries):
    """Fill a layer with one feature for each (material, geometry)."""
    features = []
    for material, geometry in geometries:
        feature = QgsFeature(layer.fields())
        feature.setAttribute(0, material)
        feature.setGeometry(geometry)
        features.append(feature)
    layer.dataProvider().truncate()
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()


# QGIS multiplies the heights of everything it draws by the scale of the terrain. Ours have
# that scale already, so it is taken out before QGIS gets them.


def triangles_geometry(triangles, scale):
    triangles = triangles / [1.0, 1.0, scale]
    geometry = QgsGeometry()
    geometry.fromWkb(triangles_wkb(triangles))
    return geometry


def line_geometry(points, scale):
    points = np.asarray(points) / [1.0, 1.0, scale]
    return QgsGeometry(
        QgsLineString(points[:, 0].tolist(), points[:, 1].tolist(), points[:, 2].tolist())
    )


def marker_matrix(flight, state, model, projection, meters_per_pixel):
    """4x4 matrix from the axes of the model to the map."""
    settings = flight.settings
    size = flight.marker_size(model, meters_per_pixel)
    heading, pitch, roll = state.attitude
    if settings["marker"] != "model":
        pitch = roll = 0.0
    nose = settings["nose"] if settings["marker"] == "model" else 0.0
    turned = camera.model_matrix(heading + projection.north(state.coord), pitch, roll, nose)
    place = projection.xyz(state.coord, state.height)
    if flight.track.level:
        place[2] += model.lift(turned) * size * projection.unit
    matrix = np.eye(4)
    matrix[:3, :3] = turned * size * projection.unit
    matrix[:3, 3] = place
    return matrix


def pose_meters_per_pixel(pose, coord):
    """Size of a pixel at the marker, for a window of the reference height."""
    if pose is None:
        return camera.meters_per_pixel(15, coord[1])
    return camera.meters_per_pixel(pose.zoom, pose.lat)


def route_extent(track, projection):
    """The route with land around it."""
    box = QgsRectangle()
    box.setNull()
    for coord in track.coords[:: max(1, len(track.coords) // 500)] + [track.coords[-1]]:
        x, y = projection.xy(coord)
        box.combineExtentWith(x, y)
    margin = max(VIEW_MARGIN_M * projection.unit, 0.25 * max(box.width(), box.height()))
    return box.buffered(margin)


_online = []


def online_heights():
    """A project of our own with the public terrain tiles as its only layer."""
    if not _online:
        source = tile_source(TILE_URL, TERRAIN_ZOOM) + "&interpretation=terrariumterrain"
        project = QgsProject()
        project.addMapLayer(QgsRasterLayer(source, "Terrain tiles", "wms"), False)
        _online.append(project)
    return _online[0]


def forget_online_heights():
    _online.clear()


def set_terrain(target, settings, projection):
    kind, layer, project = settings["terrain"], None, QgsProject.instance()
    if kind == "online":
        # Not QGIS's own online terrain: all its threads share one downloader, and 3.40 and
        # 3.44 crash. The same tiles as a layer are loaded safely.
        kind, project = "dem", online_heights()
        layer = next(iter(project.mapLayers().values()))
    elif kind == "layer":
        layer = QgsProject.instance().mapLayer(settings["terrain_layer"])
        kind = "dem" if isinstance(layer, QgsRasterLayer) else "flat"
    # Tiles of different detail do not meet exactly; the skirt closes the gaps.
    resolution, skirt = TERRAIN_GRID, 400 * projection.unit
    if old3d.Y_UP:
        old3d.set_terrain(target, kind, layer, project, resolution, skirt, projection.up)
        return
    # These classes came with QGIS 3.42.
    from qgis._3d import QgsDemTerrainSettings, QgsFlatTerrainSettings

    if kind == "dem":
        out = QgsDemTerrainSettings()
        out.setLayer(layer)
    else:
        out = QgsFlatTerrainSettings()
    out.setVerticalScale(projection.up)
    if kind != "flat":
        out.setResolution(resolution)
        out.setSkirtHeight(skirt)
    target.setTerrainSettings(out)


def light_settings(sun, live=False):
    """([lights], sky colour) for a position of the sun, or plain daylight for None."""
    azimuth, altitude = sun or (225.0, 50.0)
    color, strength, sky, _ = sunlight(altitude)
    light = QgsDirectionalLightSettings()
    light.setDirection(old3d.vector(*light_direction(azimuth, altitude)))
    light.setColor(QColor(*(int(c) for c in color)))
    light.setIntensity(strength)
    # The light of the sky, from above, so that slopes in the shade are dim but not black.
    fill = QgsDirectionalLightSettings()
    fill.setDirection(old3d.vector(0.05, 0.1, -1))
    fill.setColor(QColor(205, 222, 255))
    # Tuned so that flat ground at noon is about as bright as the map itself.
    sun_share, fill_share = (0.72, 0.25) if _gamma() else (0.55, 0.42)
    # QGIS counts lights twice when they are set in a scene that is already there.
    twice = 0.5 if live else 1.0
    fill.setIntensity(twice * fill_share * min(1.0, 0.5 + strength * 0.5))
    light.setIntensity(twice * strength * (sun_share if sun else 1.0))
    return [light, fill], _sky_color(sky if sun else DEFAULT_SKY)


def _gamma():
    """QGIS brightens its finished 3D picture since 4.2 (gamma 2.2)."""
    return Qgis.versionInt() >= 40200


def _sky_color(rgb):
    if _gamma():
        rgb = (255 * (c / 255) ** 2.2 for c in rgb)
    return QColor(*(int(c) for c in rgb))


def apply_look(target, settings, projection, sun, live=False):
    """Terrain, light and lens, for a live scene or for new settings."""
    target.setFieldOfView(camera.FIELD_OF_VIEW)
    set_terrain(target, settings, projection)
    target.setTerrainShadingEnabled(sun is not None)
    material = QgsPhongMaterialSettings()
    material.setAmbient(QColor(0, 0, 0))
    material.setSpecular(QColor(0, 0, 0))
    target.setTerrainShadingMaterial(material)
    lights, sky = light_settings(sun, live)
    target.setLightSources(lights)
    target.setBackgroundColor(sky)
    return sky


def export_settings(settings, track, projection, layers, sun):
    """New 3D settings for a picture that is not shown in a window."""
    project = QgsProject.instance()
    out = Qgs3DMapSettings()
    if old3d.Y_UP:
        old3d.prepare(out)
    out.setCrs(projection.crs)
    out.setTransformContext(project.transformContext())
    out.setPathResolver(project.pathResolver())
    out.setMapThemeCollection(project.mapThemeCollection())
    extent = route_extent(track, projection)
    out.setExtent(extent)
    middle = extent.center()
    # Old scenes do not count the height of the origin for the terrain.
    base = 0.0 if old3d.Y_UP else track.heights[0] * projection.up
    out.setOrigin(QgsVector3D(middle.x(), middle.y(), base))
    if sun is not None and settings["shadows"]:
        # Before the terrain: QGIS would look for its layer in the open project.
        reach = 4 * camera.zoom_to_distance(settings["follow_zoom"], track.at(0)[0][1])
        _enable_shadows(out, max(1500.0, min(12000.0, reach)) * projection.unit)
        out.setPathResolver(project.pathResolver())
        out.setMapThemeCollection(project.mapThemeCollection())
    apply_look(out, settings, projection, sun)
    out.setLayers(layers)
    return out


def _enable_shadows(target, distance):
    # PyQGIS has no call for shadows, but they are part of the saved settings.
    def change(_document, element):
        shadow = element.firstChildElement("shadow-rendering")
        if not shadow.isNull():
            shadow.setAttribute("shadow-rendering-enabled", "1")
            shadow.setAttribute("selected-directional-light", "0")
            # With less, the ground throws specks of shadow on itself.
            shadow.setAttribute("shadow-bias", "0.001")
            shadow.setAttribute("shadow-map-resolution", "4096")
            shadow.setAttribute("max-shadow-rendering-distance", str(int(distance)))

    old3d.change_saved(target, change)
