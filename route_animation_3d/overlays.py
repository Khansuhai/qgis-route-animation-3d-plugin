# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""What is painted over the picture: title, credit, height profile and place names."""

from collections import namedtuple

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QPolygonF

Place = namedtuple("Place", "name coord height distance")  # distance: metres along the route

INK = QColor(255, 255, 255)
PLATE = QColor(12, 18, 28, 165)
SAMPLES = 240


def _font(size, bold=False):
    font = QFont()
    font.setPixelSize(max(6, int(round(size))))
    font.setBold(bold)
    return font


def _format_distance(meters):
    return "%.0f m" % meters if meters < 1000 else "%.1f km" % (meters / 1000)


def _elided_plate(painter, text, font, x, y, max_width, plate=PLATE):
    """Text on a rounded plate with its top at y. Returns the height of the plate."""
    metrics = QFontMetricsF(font)
    pad = metrics.height() * 0.35
    text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max_width - 2 * pad)
    width = metrics.horizontalAdvance(text) + 2 * pad
    height = metrics.height() + pad
    box = QRectF(x, y, width, height)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(plate)
    painter.drawRoundedRect(box, pad * 0.7, pad * 0.7)
    painter.setPen(INK)
    painter.setFont(font)
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    return height


def _credit_plate(painter, text, font, right, bottom, max_width):
    """The whole credit, on as many lines as it needs. Returns the height of the plate."""
    metrics = QFontMetricsF(font)
    pad = metrics.height() * 0.35
    # Two kinds of flags that Qt 5 and Qt 6 only join as numbers.
    both = Qt.AlignmentFlag.AlignRight, Qt.TextFlag.TextWordWrap
    flags = sum(int(getattr(flag, "value", flag)) for flag in both)
    room = QRectF(0, 0, max_width - 2 * pad, 100000)
    words = metrics.boundingRect(room, flags, text)
    width, height = words.width() + 2 * pad + 1, words.height() + pad
    box = QRectF(right - width, bottom - height, width, height)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(PLATE)
    painter.drawRoundedRect(box, pad * 0.7, pad * 0.7)
    painter.setPen(INK)
    painter.setFont(font)
    painter.drawText(box.adjusted(pad, pad / 2, -pad, -pad / 2), flags, text)
    return height


class Profile:
    """The heights of a track, thinned out for drawing."""

    def __init__(self, track, ground=None):
        self.total = track.total
        at = [track.total * i / (SAMPLES - 1) for i in range(SAMPLES)]
        self.heights = [track.at(d)[2] for d in at]
        self.low, self.high = min(self.heights), max(self.heights)

    def draw(self, painter, box, progress, height, color):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PLATE)
        round_by = box.height() * 0.08
        painter.drawRoundedRect(box, round_by, round_by)
        font = _font(box.height() * 0.15, True)
        metrics = QFontMetricsF(font)
        pad = box.height() * 0.1
        plot = box.adjusted(pad, pad * 1.6 + metrics.height(), -pad, -pad)
        span = max(1.0, self.high - self.low)

        def spot(i, h):
            return QPointF(
                plot.left() + plot.width() * i,
                plot.bottom() - plot.height() * (0.08 + 0.92 * (h - self.low) / span),
            )

        points = [spot(i / (SAMPLES - 1), h) for i, h in enumerate(self.heights)]
        area = QPainterPath(QPointF(plot.left(), plot.bottom()))
        for p in points:
            area.lineTo(p)
        area.lineTo(plot.right(), plot.bottom())
        area.closeSubpath()
        painter.setBrush(QColor(255, 255, 255, 60))
        painter.drawPath(area)
        here = spot(progress, height)
        painter.save()
        painter.setClipRect(QRectF(plot.left(), box.top(), here.x() - plot.left(), box.height()))
        done = QColor(color)
        done.setAlpha(170)
        painter.setBrush(done)
        painter.drawPath(area)
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(INK, max(1.0, box.height() * 0.014)))
        painter.drawPolyline(QPolygonF(points))
        painter.setBrush(QColor(color))
        dot = box.height() * 0.045
        painter.drawEllipse(here, dot, dot)
        painter.setFont(font)
        text = box.adjusted(pad, pad * 0.8, -pad, 0)
        painter.drawText(
            text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "%.0f m" % height
        )
        painter.drawText(
            text,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            "%s / %s" % (_format_distance(progress * self.total), _format_distance(self.total)),
        )


def visible_places(places, state, flight, limit=4):
    """[(place, opacity)] of the places the aircraft is passing now.

    A name comes up 4 seconds before the aircraft is level with the place, or 300 m if that
    is more, and goes 2 seconds after it.
    """
    speed = flight.settings["speed"]
    before, after = max(300.0, 4 * speed), max(150.0, 2 * speed)
    out = []
    for place in places:
        ahead = place.distance - state.distance
        if -after < ahead < before:
            near = (before - ahead) if ahead > 0 else (after + ahead)
            fade = max(1.0, 0.25 * (before if ahead > 0 else after))
            out.append((abs(ahead), place, min(1.0, near / fade)))
    out.sort(key=lambda item: item[0])
    return [(place, opacity) for _, place, opacity in out[:limit]]


def draw_places(painter, shown, project, width, height):
    """A plate with the name over each place, on a thin line down to the ground."""
    size = min(width, height)
    font = _font(size * 0.03, True)
    metrics = QFontMetricsF(font)
    pad, pole, taken = metrics.height() * 0.35, size * 0.07, []
    for place, opacity in shown:
        spot = project(place.coord, place.height)
        if spot is None:
            continue
        x, y = spot
        if not (0 <= x <= width and size * 0.05 <= y <= height):
            continue
        w = min(metrics.horizontalAdvance(place.name), width * 0.6) + 2 * pad
        h = metrics.height() + pad
        left = max(4.0, min(width - w - 4, x - w / 2))
        box = QRectF(left, y - pole - h, w, h)
        while any(box.intersects(other) for other in taken):
            box.translate(0, -h * 1.15)
        if box.top() < 0:
            continue
        taken.append(box)
        painter.save()
        painter.setOpacity(opacity)
        painter.setPen(QPen(INK, max(1.0, size * 0.002)))
        painter.drawLine(QPointF(x, y), QPointF(x, box.bottom()))
        painter.setBrush(INK)
        painter.drawEllipse(QPointF(x, y), size * 0.004, size * 0.004)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PLATE)
        painter.drawRoundedRect(box, pad * 0.7, pad * 0.7)
        painter.setPen(INK)
        painter.setFont(font)
        text = metrics.elidedText(place.name, Qt.TextElideMode.ElideRight, w - 2 * pad)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


def draw(painter, width, height, flight, state, project, profile=None, places=(), credit=""):
    """Everything on top of one frame."""
    painter.save()
    painter.setRenderHint(painter.RenderHint.Antialiasing)
    settings, size = flight.settings, min(width, height)
    margin = size * 0.03
    tall = height > width * 1.2
    if places:
        draw_places(painter, visible_places(places, state, flight), project, width, height)
    if settings["title"]:
        # Reels and Shorts cover the top and the bottom of a tall video with buttons.
        top = height * 0.1 if tall else margin
        _elided_plate(
            painter,
            settings["title"],
            _font(size * 0.045, True),
            margin,
            top,
            width - 2 * margin,
        )
    bottom = height - margin
    if credit:
        font = _font(max(9.0, size * 0.018))
        bottom -= _credit_plate(painter, credit, font, width - margin, bottom, width - 2 * margin)
    if profile is not None:
        box_height = size * 0.16
        low = height * 0.8 if tall else bottom - margin * 0.5
        box_width = width - 2 * margin if tall else max(width * 0.42, size * 0.75)
        box = QRectF(margin, low - box_height, box_width, box_height)
        profile.draw(painter, box, state.progress, state.height, settings["color"])
    painter.restore()
