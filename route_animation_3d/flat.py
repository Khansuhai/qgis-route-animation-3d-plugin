# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The 2D picture: trail and marker painted over a north-up or turned map."""

import math

import numpy as np
from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import (
    QBrush,
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)

from .core.models import BODY
from .core.sun import sunlight

SPRITE = 384  # pixels for one unit of a model


class Sprites:
    """The aircraft seen from above, painted once per colour. Rotors are turned pictures."""

    def __init__(self, model, color):
        self.model = model
        at_rest = model.part_matrices(0.0)
        # Paint from the lowest part to the highest.
        order = sorted(range(len(model.parts)), key=lambda i: self._top(i, at_rest[i]))
        self.reach = float(np.abs(model.points[:, [0, 2]]).max()) or 1.0
        self.images = [
            (i, at_rest[i], self._paint(model.parts[i], at_rest[i], color)) for i in order
        ]

    def _top(self, index, matrix):
        corners = np.concatenate(list(self.model.parts[index].triangles.values()))
        return float((corners.reshape(-1, 3) @ matrix[1, :3] + matrix[1, 3]).max())

    def _paint(self, part, matrix, color):
        image = QImage(SPRITE, SPRITE, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        faces = []
        light = np.array([0.35, 0.85, 0.4])
        for key, triangles in part.triangles.items():
            material = self.model.materials[key]
            base = QColor(color if material.name == BODY else material.color)
            points = triangles @ matrix[:3, :3].T + matrix[:3, 3]
            normal = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
            normal /= np.maximum(1e-12, np.linalg.norm(normal, axis=1))[:, None]
            shade = 0.55 + 0.5 * np.clip(normal @ light, 0, 1)
            for p, up, s in zip(points, normal[:, 1], shade):
                if up <= 0 and material.opacity >= 1:
                    continue  # faces down
                shown = QColor(*(min(255, int(c * s)) for c in base.getRgb()[:3]))
                shown.setAlphaF(material.opacity)
                faces.append((p[:, 1].mean(), p, shown))
        faces.sort(key=lambda face: face[0])
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = SPRITE / 2 / self.reach
        for _, p, shown in faces:
            painter.setBrush(shown)
            painter.setPen(QPen(shown, 0.6) if shown.alpha() == 255 else Qt.PenStyle.NoPen)
            # Seen from above with the nose up: +X of the model is its left side.
            painter.drawPolygon(
                QPolygonF(
                    [QPointF(SPRITE / 2 - x * scale, SPRITE / 2 - z * scale) for x, _, z in p]
                )
            )
        painter.end()
        return image

    def draw(self, painter, size, seconds, roll):
        """Paint around the origin with the nose up; `size` is pixels for one unit."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(math.cos(math.radians(roll)), 1)
        half = self.reach * size
        now = self.model.part_matrices(seconds)
        for index, rest, image in self.images:
            painter.save()
            turn = now[index][:3, :3] @ np.linalg.inv(rest[:3, :3])
            if abs(turn[1, 1]) > 0.99:  # turns about the upright axis, like a rotor
                x, y = -rest[0, 3] * size, -rest[2, 3] * size
                painter.translate(x, y)
                painter.rotate(-math.degrees(math.atan2(turn[0, 2], turn[0, 0])))
                painter.translate(-x, -y)
            painter.drawImage(QRectF(-half, -half, 2 * half, 2 * half), image)
            painter.restore()
        painter.restore()


def tint(painter, width, height, sun):
    """Colour the map like the light at that time of day."""
    if sun is None:
        return
    red, green, blue, opacity = sunlight(sun[1])[3]
    color = QColor(int(red), int(green), int(blue))
    color.setAlphaF(max(0.0, min(1.0, opacity)))
    if color.alpha():
        painter.fillRect(QRectF(0, 0, width, height), color)


def draw_trail(painter, flight, state, to_pixel, scale):
    track = flight.track
    count = int(np.searchsorted(track.cumulative, state.distance, side="right"))
    step = max(1, count // 1500)
    points = [to_pixel(c) for c in track.coords[:count:step]] + [to_pixel(state.coord)]
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(*p) for p in points]))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for color, width in ((QColor(255, 255, 255, 150), 6.5), (flight.settings["color"], 4)):
        pen = QPen(QColor(color), width * scale)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPath(path)


def draw_marker(painter, flight, state, sprites, to_pixel, turn, meters_per_pixel, scale):
    """`turn` is the direction of true north on the picture, in degrees clockwise."""
    settings = flight.settings
    style = settings["marker"]
    if style == "none":
        return
    painter.save()
    painter.translate(QPointF(*to_pixel(state.coord)))
    color = QColor(settings["color"])
    outline = QPen(QColor(255, 255, 255), 2.5 * scale)
    if style == "point":
        painter.setPen(outline)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(0, 0), 8 * scale, 8 * scale)
    elif style == "arrow":
        painter.rotate(state.bearing + turn)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(outline)
        painter.setBrush(QBrush(color))
        s = scale * 34 / 64
        shape = ((0, -26), (22, 24), (0, 12), (-22, 24))
        painter.drawPolygon(QPolygonF([QPointF(x * s, y * s) for x, y in shape]))
    elif sprites is not None:
        heading, _, roll = state.attitude
        painter.rotate(heading + turn + settings["nose"])
        # Meters per pixel of the picture as a map window of the usual size would have it.
        size = flight.marker_size(sprites.model, meters_per_pixel * scale)
        sprites.draw(painter, size / meters_per_pixel, state.seconds, roll)
    painter.restore()


def draw(painter, flight, state, sprites, to_pixel, turn, meters_per_pixel, scale=1.0):
    """Trail and marker."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if flight.settings["trail"]:
        draw_trail(painter, flight, state, to_pixel, scale)
    if not state.pilot:
        draw_marker(painter, flight, state, sprites, to_pixel, turn, meters_per_pixel, scale)
    painter.restore()


class FlatCamera:
    """A 2D picture of the map: centre, scale and turn, in the CRS of the project."""

    def __init__(self, projection, center, map_per_pixel, bearing, width, height):
        self.projection = projection
        self.center = center  # map coordinates
        self.map_per_pixel = map_per_pixel
        self.bearing = bearing  # direction at the top of the picture, from grid north
        self.size = (width, height)
        a = math.radians(bearing)
        self._cos, self._sin = math.cos(a), math.sin(a)

    def to_pixel(self, coord, *_):
        x, y = self.projection.xy(coord)
        dx, dy = (
            (x - self.center[0]) / self.map_per_pixel,
            (y - self.center[1]) / self.map_per_pixel,
        )
        return (
            self.size[0] / 2 + dx * self._cos - dy * self._sin,
            self.size[1] / 2 - dx * self._sin - dy * self._cos,
        )

    def turn(self, coord):
        return self.projection.north(coord) - self.bearing

    @property
    def meters_per_pixel(self):
        return self.map_per_pixel / self.projection.unit

    def background_transform(self, image_center, image_map_per_pixel, image_size):
        """Places a north-up picture of a larger area under this one."""
        out = QTransform()
        out.translate(self.size[0] / 2, self.size[1] / 2)
        out.rotate(-self.bearing)
        k = image_map_per_pixel / self.map_per_pixel
        out.scale(k, k)
        out.translate(
            (image_center[0] - self.center[0]) / image_map_per_pixel - image_size / 2,
            -(image_center[1] - self.center[1]) / image_map_per_pixel - image_size / 2,
        )
        return out
