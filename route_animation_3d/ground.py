# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Heights of the ground, from a raster layer or from the public terrain tiles."""

import math
from functools import partial

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsNetworkAccessManager,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
)
from qgis.PyQt.QtCore import QObject, QUrl
from qgis.PyQt.QtGui import QImage
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from .replies import when_done

TILE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TILE_CREDIT = "Terrain: Mapzen, AWS Terrain Tiles"
TILE_PIXELS = 256
MAX_ZOOM = 13
CAMERA_ZOOM = 11  # pixels of about 60 m: enough to keep the camera out of a mountain
MAX_TILES = 48
KEEP_TILES = 400
TIMEOUT_MS = 20000
WGS84 = "EPSG:4326"


def _tile(lng, lat, zoom):
    """Tile coordinates with a fraction."""
    n = 2**zoom
    lat = max(-85.05, min(85.05, lat))
    x = (((lng + 180) % 360) / 360) * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, min(max(y, 0.0), n - 1e-9)


class Ground(QObject):
    """Answers "how high is the ground at these points", asking the network if needed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tiles = {}  # (z, x, y) -> QImage, or None when it could not be loaded
        self._request = 0
        self._replies = []
        self._near = {}  # heights already looked up for the camera

    def heights(self, coords, settings, done):
        """Call done(list of heights or None). A newer call drops an older one."""
        self._request += 1
        self._stop_replies()
        mode = settings["terrain"]
        if mode == "layer":
            done(self._from_layer(coords, settings["terrain_layer"]))
        elif mode == "online" and coords:
            self._from_tiles(coords, done, self._request)
        else:
            done([0.0] * len(coords))

    def cancel(self):
        self._request += 1
        self._stop_replies()

    def _stop_replies(self):
        replies, self._replies = self._replies, []
        for reply in replies:
            reply.abort()

    def at(self, lng, lat, settings):
        """Height of one point now, or None when it is not known (yet)."""
        mode = settings["terrain"]
        if mode == "flat":
            return 0.0
        if mode == "layer":
            key = (settings["terrain_layer"], round(lng, 4), round(lat, 4))
            if key not in self._near:
                if len(self._near) > 50000:
                    self._near.clear()
                self._near[key] = self._from_layer([(lng, lat)], key[0])[0]
            return self._near[key]
        x, y = _tile(lng, lat, CAMERA_ZOOM)
        tile = (CAMERA_ZOOM, int(x), int(y))
        if tile not in self._tiles:
            self._tiles[tile] = None
            self._fetch([tile], lambda: None)
        return self._sample(lng, lat, CAMERA_ZOOM)

    def prepare(self, coords, settings, done):
        """Load what `at` needs for these points."""
        tiles = set()
        if settings["terrain"] == "online":
            for lng, lat in coords:
                x, y = _tile(lng, lat, CAMERA_ZOOM)
                tiles.add((CAMERA_ZOOM, int(x), int(y)))
        self._fetch([t for t in tiles if self._tiles.get(t) is None], done)

    def _from_layer(self, coords, layer_id):
        layer = QgsProject.instance().mapLayer(layer_id)
        if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
            return [None] * len(coords)
        transform = QgsCoordinateTransform(
            QgsCoordinateReferenceSystem(WGS84), layer.crs(), QgsProject.instance()
        )
        provider, out = layer.dataProvider(), []
        for lng, lat in coords:
            point = transform.transform(QgsPointXY((lng + 180) % 360 - 180, lat))
            value, ok = provider.sample(point, 1)
            out.append(value if ok and math.isfinite(value) else None)
        return out

    def _from_tiles(self, coords, done, request):
        zoom = MAX_ZOOM
        while True:
            wanted = set()
            for lng, lat in coords:
                x, y = _tile(lng, lat, zoom)
                wanted.add((zoom, int(x), int(y)))
            if len(wanted) <= MAX_TILES or zoom == 0:
                break
            zoom -= 1
        if len(self._tiles) > KEEP_TILES:
            self._tiles.clear()
        missing = [t for t in wanted if self._tiles.get(t) is None]

        def finish():
            if request == self._request:
                self._request += 1
                done([self._sample(lng, lat, zoom) for lng, lat in coords])

        self._fetch(missing, finish)

    def _fetch(self, tiles, done):
        """Load tiles, then call done() once, also when some did not come."""
        waiting = {"count": len(tiles), "done": False}

        def finish():
            if not waiting["done"]:
                waiting["done"] = True
                done()

        if not tiles:
            finish()
            return

        def loaded(reply, tile):
            if reply in self._replies:
                self._replies.remove(reply)
            if reply.error() == QNetworkReply.NetworkError.NoError:
                image = QImage.fromData(reply.readAll())
                if not image.isNull():
                    self._tiles[tile] = image.convertToFormat(QImage.Format.Format_RGB32)
            reply.deleteLater()
            waiting["count"] -= 1
            if waiting["count"] == 0:
                finish()

        for z, x, y in tiles:
            url = TILE_URL.format(z=z, x=x, y=y)
            query = QNetworkRequest(QUrl(url))
            query.setAttribute(
                QNetworkRequest.Attribute.CacheLoadControlAttribute,
                QNetworkRequest.CacheLoadControl.PreferCache,
            )
            query.setTransferTimeout(TIMEOUT_MS)
            reply = QgsNetworkAccessManager.instance().get(query)
            self._replies.append(reply)
            when_done(reply, partial(loaded, reply, (z, x, y)))

    def _sample(self, lng, lat, zoom):
        """Height between the four nearest pixels."""
        x, y = _tile(lng, lat, zoom)
        px, py = x * TILE_PIXELS - 0.5, y * TILE_PIXELS - 0.5
        x0, y0 = math.floor(px), math.floor(py)
        fx, fy = px - x0, py - y0
        total = weight = 0.0
        for dx, dy, w in (
            (0, 0, (1 - fx) * (1 - fy)),
            (1, 0, fx * (1 - fy)),
            (0, 1, (1 - fx) * fy),
            (1, 1, fx * fy),
        ):
            gx, gy = x0 + dx, y0 + dy
            image = self._tiles.get((zoom, gx // TILE_PIXELS, gy // TILE_PIXELS))
            if image is not None and w > 0:
                rgb = image.pixel(gx % TILE_PIXELS, gy % TILE_PIXELS)
                red, green, blue = (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255
                total += w * (red * 256 + green + blue / 256 - 32768)
                weight += w
        return total / weight if weight else None
