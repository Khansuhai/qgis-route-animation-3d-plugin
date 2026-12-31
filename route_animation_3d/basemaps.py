# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background maps. Each entry follows the terms of its provider and shows its credit.

Google and Esri satellite pictures need the user's own key: both only allow their tiles
through a keyed service. There is no hidden address in this list.
"""

import json
from collections import namedtuple

from qgis.core import (
    QgsApplication,
    QgsAuthMethodConfig,
    QgsNetworkAccessManager,
    QgsProject,
    QgsRasterLayer,
    QgsSettings,
)
from qgis.PyQt.QtCore import QByteArray, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from .replies import when_done

Basemap = namedtuple("Basemap", "key name layers key_kind note")
Tiles = namedtuple("Tiles", "name url zoom credit")

OSM = "© OpenStreetMap contributors"
SENTINEL = (
    "EOxCloudless https://cloudless.eox.at by EOX IT Services GmbH "
    "(Contains modified Copernicus Sentinel data 2024)"
)
_EOX = "https://tiles.maps.eox.at/wmts/1.0.0/%s/default/%s/{z}/{y}/{x}.%s"
_SATELLITE = Tiles("Satellite", _EOX % ("s2cloudless-2024_3857", "g", "jpg"), 15, SENTINEL)
_NAMES = Tiles(
    "Place names",
    _EOX % ("overlay_bright_3857", "g", "png"),
    15,
    OSM + ", overlay by EOX",
)
_USGS = "https://basemap.nationalmap.gov/arcgis/rest/services/%s/MapServer/tile/{z}/{y}/{x}"
_ESRI = "https://ibasemaps-api.arcgis.com/arcgis/rest/services/%s/MapServer/tile/{z}/{y}/{x}"
ESRI_CREDIT = "Powered by Esri | Esri, Maxar, Earthstar Geographics, and the GIS User Community"
GOOGLE_CREDIT = "Google Maps"
GOOGLE_SESSION = "https://tile.googleapis.com/v1/createSession"
# How QGIS sends each key: in a header, so it is in no address and in no project file.
KEY_METHODS = {
    "google": ("APIHeader", "X-Goog-Api-Key", "Google Map Tiles key"),
    "esri": ("EsriToken", "token", "ArcGIS key"),
}
SETTINGS = "route_animation_3d/"

BASEMAPS = (
    Basemap(
        "s2", "Satellite, no names (Sentinel-2)", (_SATELLITE,), "", "Free for non-commercial use."
    ),
    Basemap(
        "s2_names",
        "Satellite with names (Sentinel-2)",
        (_NAMES, _SATELLITE),
        "",
        "Free for non-commercial use.",
    ),
    Basemap(
        "osm",
        "OpenStreetMap",
        (Tiles("OpenStreetMap", "https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19, OSM),),
        "",
        "",
    ),
    Basemap(
        "topo",
        "OpenTopoMap (hills and contours)",
        (
            Tiles(
                "OpenTopoMap",
                "https://tile.opentopomap.org/{z}/{x}/{y}.png",
                17,
                "Map data: %s, SRTM | Map: © OpenTopoMap (CC-BY-SA)" % OSM,
            ),
        ),
        "",
        "",
    ),
    Basemap(
        "usgs",
        "USGS aerial photos (United States only)",
        (Tiles("USGS Imagery", _USGS % "USGSImageryOnly", 16, "USGS The National Map"),),
        "",
        "Public domain.",
    ),
    Basemap("google", "Google satellite, no names", (), "google", ""),
    Basemap("google_names", "Google satellite with names", (), "google", ""),
    Basemap("esri", "Esri World Imagery (sharp satellite)", (), "esri", ""),
)


class BasemapError(Exception):
    """The map could not be added. The message says why."""


def by_key(key):
    return next(b for b in BASEMAPS if b.key == key)


def add_basemap(key, api_key, done, failed):
    """Add the layers of a background map to the bottom of the project.

    An empty key means the one that was saved before.
    """
    basemap = by_key(key)
    if basemap.key_kind and not api_key and not has_key(basemap.key_kind):
        failed("This map needs your own key.")
        return
    login = _login(basemap.key_kind, api_key) if basemap.key_kind else ""
    if basemap.key_kind == "google":
        _google_session(basemap, login, done, failed)
    elif basemap.key_kind == "esri":
        url = _ESRI % "World_Imagery"
        done(_add([Tiles("Esri World Imagery", url, 19, ESRI_CREDIT)], login))
    else:
        done(_add(basemap.layers))


def _quoted(text):
    return bytes(QUrl.toPercentEncoding(text)).decode("ascii")


def tile_source(url, zoom):
    """The source of a map made of tiles. QGIS before 4 does not decode an address that is
    encoded as a whole, so only the sign that would end it is."""
    return "type=xyz&url=%s&zmin=0&zmax=%d" % (url.replace("&", "%26"), zoom)


def has_key(kind):
    login = QgsSettings().value(SETTINGS + "login_" + kind, "", str)
    return bool(login) and login in QgsApplication.authManager().configIds()


def _login(kind, api_key):
    """Keep the key in the encrypted store of QGIS. Returns its id there."""
    manager, name = QgsApplication.authManager(), SETTINGS + "login_" + kind
    login = QgsSettings().value(name, "", str) if has_key(kind) else ""
    if not api_key:
        return login
    method, field, title = KEY_METHODS[kind]
    config = QgsAuthMethodConfig(method)
    config.setName("Route Animation 3D: " + title)
    config.setConfig(field, api_key)
    if login:
        config.setId(login)
        kept = manager.updateAuthenticationConfig(config)
    else:
        kept = manager.storeAuthenticationConfig(config)
        kept = kept[0] if isinstance(kept, tuple) else kept
    if not kept or not config.id():
        raise BasemapError("The key was not saved, because the QGIS password store is locked.")
    QgsSettings().setValue(name, config.id())
    return config.id()


def _add(tiles, login=""):
    project = QgsProject.instance()
    root, out = project.layerTreeRoot(), []
    for tile in tiles:
        source = tile_source(tile.url, tile.zoom)
        if login:
            source += "&authcfg=" + login
        layer = QgsRasterLayer(source, tile.name, "wms")
        if not layer.isValid():
            raise BasemapError("QGIS could not open " + tile.name)
        # QGIS 3.38 moved the credit of a layer to its server properties.
        home = layer.serverProperties()
        (home if hasattr(home, "setAttribution") else layer).setAttribution(tile.credit)
        layer.setCustomProperty("route_animation_3d/credit", tile.credit)
        project.addMapLayer(layer, False)
        root.addLayer(layer)
        out.append(layer)
    return out


def _google_session(basemap, login, done, failed):
    """Google's Map Tiles API gives out a session first."""
    body = {"mapType": "satellite", "language": "en-US", "region": "US"}
    if basemap.key == "google_names":
        body["layerTypes"] = ["layerRoadmap"]
    request = QNetworkRequest(QUrl(GOOGLE_SESSION))
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
    if not QgsApplication.authManager().updateNetworkRequest(request, login):
        raise BasemapError("The key could not be read, because the QGIS password store is locked.")
    reply = QgsNetworkAccessManager.instance().post(
        request, QByteArray(json.dumps(body).encode("utf-8"))
    )

    def finish():
        data = bytes(reply.readAll()).decode("utf-8", "replace")
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        reply.deleteLater()
        try:
            answer = json.loads(data)
        except ValueError:
            answer = {}
        if not isinstance(answer, dict):
            answer = {}
        session = answer.get("session")
        if not ok or not session:
            detail = answer.get("error")
            detail = detail.get("message", "") if isinstance(detail, dict) else ""
            failed("Google refused the key. " + str(detail))
            return
        url = "https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session=" + _quoted(str(session))
        try:
            layers = _add([Tiles(basemap.name, url, 21, GOOGLE_CREDIT)], login)
        except BasemapError as error:
            failed(str(error))
            return
        done(layers)

    when_done(reply, finish)


def is_google(layer):
    source = QUrl.fromPercentEncoding(layer.source().encode("utf-8")).lower()
    return isinstance(layer, QgsRasterLayer) and (
        "googleapis.com/v1/2dtiles" in source or ".google.com/" in source
    )


def credits(layers):
    """Credits of the visible layers, without repeats."""
    out = []
    for layer in layers:
        credit = layer.customProperty("route_animation_3d/credit") or ""
        if not credit and isinstance(layer, QgsRasterLayer):
            home = layer.serverProperties()
            credit = (home if hasattr(home, "attribution") else layer).attribution()
            if not credit:
                credit = "; ".join(layer.metadata().rights())
            if not credit and "tile.openstreetmap.org" in layer.source():
                credit = OSM
        if credit and credit not in out:
            out.append(credit)
    return out
