# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Names along the route, from a point layer or from OpenStreetMap."""

import json

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsFeatureRequest,
    QgsField,
    QgsGeometry,
    QgsNetworkAccessManager,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QByteArray, QMetaType, QUrl, QVariant
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from .core.track import nearest_distance
from .overlays import Place
from .replies import when_done

# PyQGIS takes the new names of field types since 3.38.
TEXT = QMetaType.Type.QString if Qgis.versionInt() >= 33800 else QVariant.String
OVERPASS = "https://overpass-api.de/api/interpreter"
MAX_PLACES = 2000
LAYER_NAME = "Places along the route"
KINDS = "city|town|village|hamlet|suburb|locality"
NATURE = "peak|volcano|mountain_pass|glacier|saddle"


def name_field(layer):
    """The field that most likely holds the names."""
    fields = [f.name() for f in layer.fields()]
    for wanted in ("name", "name_en", "name:en", "title", "label", "place"):
        for field in fields:
            if field.lower() == wanted:
                return field
    texts = [f.name() for f in layer.fields() if not f.isNumeric()]
    return (texts or fields or [""])[0]


def from_layer(settings, track):
    """Places of the chosen layer that are near enough to the route."""
    project = QgsProject.instance()
    layer = project.mapLayer(settings["places_layer"])
    if (
        not isinstance(layer, QgsVectorLayer)
        or layer.geometryType() != QgsWkbTypes.GeometryType.PointGeometry
        or not track
    ):
        return []
    field = settings["places_field"] or name_field(layer)
    if layer.fields().lookupField(field) < 0:
        return []
    transform = QgsCoordinateTransform(
        layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), project
    )
    out, reach = [], settings["places_reach"]
    for feature in layer.getFeatures(QgsFeatureRequest().setLimit(MAX_PLACES)):
        name, geometry = feature[field], feature.geometry()
        if not name or geometry.isEmpty():
            continue
        try:
            point = transform.transform(geometry.centroid().asPoint())
        except QgsCsException:
            continue
        coord = (point.x(), point.y())
        distance, off = nearest_distance(track, coord)
        if off <= reach:
            out.append(Place(str(name), coord, None, distance))
    out.sort(key=lambda place: place.distance)
    return out


def with_heights(places, heights, fallback):
    return [p._replace(height=h if h is not None else fallback) for p, h in zip(places, heights)]


def overpass_query(track, reach):
    """Question for the Overpass service: named places and summits near the route."""
    step = max(1, len(track.coords) // 60)
    line = ",".join(
        "%.4f,%.4f" % (lat, (lng + 180) % 360 - 180) for lng, lat in track.coords[::step]
    )
    around = "(around:%d,%s)" % (min(20000, reach), line)
    return (
        "[out:json][timeout:25];("
        'node["place"~"^(%s)$"]["name"]%s;node["natural"~"^(%s)$"]["name"]%s;);out %d;'
        % (KINDS, around, NATURE, around, MAX_PLACES)
    )


def parse_overpass(text):
    """[(name, kind, lng, lat)]"""
    out = []
    for item in json.loads(text).get("elements", []):
        tags = item.get("tags", {})
        name = tags.get("name:en") or tags.get("name")
        if name and "lon" in item and "lat" in item:
            kind = tags.get("place") or tags.get("natural") or ""
            out.append((name, kind, float(item["lon"]), float(item["lat"])))
    return out


def download(track, reach, done, failed):
    """Ask OpenStreetMap for names near the route. done(layer) gets a new point layer."""
    request = QNetworkRequest(QUrl(OVERPASS))
    request.setHeader(
        QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded"
    )
    body = b"data=" + bytes(QUrl.toPercentEncoding(overpass_query(track, reach)))
    reply = QgsNetworkAccessManager.instance().post(request, QByteArray(body))

    def finish():
        data = bytes(reply.readAll()).decode("utf-8", "replace")
        error = reply.error()
        reply.deleteLater()
        if error != QNetworkReply.NetworkError.NoError:
            failed("OpenStreetMap did not answer. Try again in a minute.")
            return
        try:
            found = parse_overpass(data)
        except (AttributeError, TypeError, ValueError):
            failed("OpenStreetMap is busy. Try again in a minute.")
            return
        if not found:
            failed("OpenStreetMap has no names near this route. Try a larger distance.")
            return
        done(places_layer(found))

    when_done(reply, finish)


def places_layer(found):
    layer = QgsVectorLayer("Point?crs=EPSG:4326", LAYER_NAME, "memory")
    provider = layer.dataProvider()
    provider.addAttributes([QgsField("name", TEXT), QgsField("kind", TEXT)])
    layer.updateFields()
    features = []
    for name, kind, lng, lat in found:
        feature = QgsFeature(layer.fields())
        feature.setAttributes([name, kind])
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lng, lat)))
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    layer.setCustomProperty("route_animation_3d/credit", "© OpenStreetMap contributors")
    return layer
