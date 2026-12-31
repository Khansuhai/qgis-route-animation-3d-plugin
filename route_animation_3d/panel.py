# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panel. Every control shows one setting and changes it through the controller."""

import html
import math
import os
import time

from qgis.core import Qgis, QgsApplication, QgsMapLayerProxyModel, QgsProject, QgsSettings
from qgis.gui import (
    QgsCollapsibleGroupBoxBasic,
    QgsColorButton,
    QgsDockWidget,
    QgsFieldComboBox,
    QgsMapLayerComboBox,
)
from qgis.PyQt.QtCore import QDate, Qt, QTime, QTimer, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices, QPainter
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyle,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import basemaps, encode, gpx
from .core import flightplan
from .core.settings import FRAME_RATES
from .overlays import _format_distance, visible_places
from .plan_tool import PlanTool

FFMPEG_PAGE = "https://ffmpeg.org/download.html"
SLIDER_STEPS = 1000


class SliderSpin(QWidget):
    """A slider and a number box for the same value."""

    def __init__(self, low, high, step, decimals, suffix, changed, logarithmic=False):
        super().__init__()
        self.low, self.high, self.log = low, high, logarithmic
        self.changed = changed
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.box = QDoubleSpinBox()
        self.box.setRange(low, high)
        self.box.setSingleStep(step)
        self.box.setDecimals(decimals)
        self.box.setSuffix(suffix)
        self.box.setKeyboardTracking(False)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider, 1)
        row.addWidget(self.box)
        self.step = step
        self.slider.valueChanged.connect(self._slid)
        self.box.valueChanged.connect(self._typed)

    def _to_slider(self, value):
        if self.log:
            share = math.log(value / self.low) / math.log(self.high / self.low)
        else:
            share = (value - self.low) / (self.high - self.low)
        return int(round(share * SLIDER_STEPS))

    def _slid(self, position):
        share = position / SLIDER_STEPS
        if self.log:
            value = self.low * (self.high / self.low) ** share
        else:
            value = self.low + (self.high - self.low) * share
        value = round(value / self.step) * self.step
        self.box.setValue(max(self.low, min(self.high, value)))

    def _typed(self, value):
        self.slider.blockSignals(True)
        self.slider.setValue(self._to_slider(value))
        self.slider.blockSignals(False)
        self.changed(value)

    def show_value(self, value):
        for widget, v in ((self.slider, self._to_slider(value)), (self.box, value)):
            widget.blockSignals(True)
            widget.setValue(v)
            widget.blockSignals(False)


class ProfileStrip(QWidget):
    """The height profile in the panel. A click jumps to that place."""

    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.state = None
        self.setMinimumHeight(74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.tr("Height along the route. Click to jump there."))
        self.setAccessibleName(self.tr("Height profile"))

    def paintEvent(self, _):
        profile = self.controller.profile
        if profile is None or self.state is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        profile.draw(
            painter,
            overlay_box(self),
            self.state.progress,
            self.state.height,
            self.controller.settings["color"],
        )
        painter.end()

    def _seek(self, event):
        x = event.position().x() if hasattr(event, "position") else event.x()
        pad = self.height() * 0.1
        self.controller.seek((x - pad) / max(1, self.width() - 2 * pad))

    mousePressEvent = _seek

    def mouseMoveEvent(self, event):
        self._seek(event)


def overlay_box(widget):
    from qgis.PyQt.QtCore import QRectF

    return QRectF(0, 0, widget.width(), widget.height())


class Panel(QgsDockWidget):
    def __init__(self, controller, iface):
        super().__init__(iface.mainWindow())
        self.controller, self.iface = controller, iface
        self.setObjectName("RouteAnimation3DPanel")
        self.setWindowTitle(self.tr("Route Animation 3D"))
        self.loading = False
        self.show_functions = []  # each puts a setting into its control
        self.tool = PlanTool(iface.mapCanvas(), controller)
        self.tool.activated.connect(lambda: self.plan_button.setChecked(True))
        self.tool.deactivated.connect(lambda: self.plan_button.setChecked(False))
        self.stretches = []
        self.export_started = 0.0

        body = QWidget()
        self.column = QVBoxLayout(body)
        self.column.setSpacing(6)
        self._player()
        self._route()
        self._plan()
        self._marker()
        self._camera()
        self._map()
        self._sun()
        self._extras()
        self._video()
        self.column.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(body)
        self.setWidget(area)

        controller.settings_changed.connect(self.show_settings)
        controller.track_changed.connect(self.show_track)
        controller.ticked.connect(self.show_state)
        controller.playing_changed.connect(self.show_playing)
        controller.view3d_changed.connect(self.view_button.setChecked)
        controller.message.connect(self.say)
        controller.model_asked.connect(self.ask_model)
        QgsSettings().remove("route_animation_3d/keys")  # version 0.1.0 kept them as plain text
        controller.export_progress.connect(self.show_export)
        controller.export_ended.connect(self.export_ended)
        self.show_settings()
        self.show_track()
        bar = area.verticalScrollBar().sizeHint().width()
        area.setMinimumWidth(body.minimumSizeHint().width() + bar)

    # -- small builders -----------------------------------------------------------

    def _group(self, title, collapsed=False):
        group = QgsCollapsibleGroupBoxBasic(title)
        form = QFormLayout(group)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        self.column.addWidget(group)
        group.setCollapsed(collapsed)
        return form

    def _set(self, **changes):
        if not self.loading:
            self.controller.set(**changes)

    def _slider(self, form, label, key, low, high, step, decimals, suffix, log=False, tip=""):
        widget = SliderSpin(
            low, high, step, decimals, suffix, lambda v: self._set(**{key: float(v)}), log
        )
        widget.setToolTip(tip)
        widget.box.setAccessibleName(label)
        widget.slider.setAccessibleName(label)
        self.show_functions.append(lambda s: widget.show_value(max(low, min(high, s[key]))))
        form.addRow(label, widget)
        return widget

    def _choice(self, form, label, key, options, tip=""):
        widget = QComboBox()
        for value, text in options:
            widget.addItem(text, value)
        widget.setToolTip(tip)
        widget.activated.connect(lambda _: self._set(**{key: widget.currentData()}))
        self.show_functions.append(
            lambda s: widget.setCurrentIndex(max(0, widget.findData(s[key])))
        )
        form.addRow(label, widget)
        return widget

    def _check(self, form, label, key, tip=""):
        widget = QCheckBox(label)
        widget.setToolTip(tip)
        widget.toggled.connect(lambda on: self._set(**{key: on}))
        self.show_functions.append(lambda s: widget.setChecked(s[key]))
        if form is not None:
            form.addRow(widget)
        return widget

    def _text(self, form, label, key, hint=""):
        widget = QLineEdit()
        widget.setPlaceholderText(hint)
        widget.editingFinished.connect(lambda: self._set(**{key: widget.text()}))
        self.show_functions.append(lambda s: None if widget.hasFocus() else widget.setText(s[key]))
        form.addRow(label, widget)
        return widget

    def _layer_box(self, form, label, key, kinds):
        widget = QgsMapLayerComboBox()
        widget.setFilters(kinds)
        widget.setAllowEmptyLayer(True)
        widget.layerChanged.connect(lambda layer: self._set(**{key: layer.id() if layer else ""}))
        self.show_functions.append(
            lambda s: widget.setLayer(QgsProject.instance().mapLayer(s[key]))
        )
        form.addRow(label, widget)
        return widget

    @staticmethod
    def _row_visible(form, widget, visible):
        label = form.labelForField(widget)
        if label is not None:
            label.setVisible(visible)
        widget.setVisible(visible)

    @staticmethod
    def _buttons(*buttons):
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        for button in buttons:
            row.addWidget(button)
        return holder

    def _note(self, form=None):
        label = QLabel()
        label.setWordWrap(True)
        label.setVisible(False)
        if form is not None:
            form.addRow(label)
        return label

    # -- sections -----------------------------------------------------------------

    def _player(self):
        top = QWidget()
        column = QVBoxLayout(top)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.play_button = QPushButton()
        self.play_button.setDefault(True)
        self.play_button.clicked.connect(self._toggle_play)
        self.loop = QToolButton()
        self.loop.setIcon(QgsApplication.getThemeIcon("/mActionRefresh.svg"))
        self.loop.setCheckable(True)
        self.loop.setToolTip(self.tr("Start again at the end"))
        self.loop.setAccessibleName(self.tr("Loop"))
        self.loop.toggled.connect(lambda on: self._set(loop=on))
        self.show_functions.append(lambda s: self.loop.setChecked(s["loop"]))
        self.view_button = QPushButton(self.tr("3D view"))
        self.view_button.setIcon(QgsApplication.getThemeIcon("/mActionNew3DMap.svg"))
        self.view_button.setCheckable(True)
        self.view_button.clicked.connect(self._toggle_3d)
        row.addWidget(self.play_button, 1)
        row.addWidget(self.loop)
        row.addWidget(self.view_button)
        column.addLayout(row)
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 10000)
        self.progress.setAccessibleName(self.tr("Progress"))
        self.progress.valueChanged.connect(
            lambda v: None if self.loading else self.controller.seek(v / 10000)
        )
        column.addWidget(self.progress)
        self.strip = ProfileStrip(self.controller)
        column.addWidget(self.strip)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)  # it shows names from the data
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.column.addWidget(top)

    def _route(self):
        form = self._group(self.tr("Route"))
        self.layer = self._layer_box(
            form, self.tr("Line layer"), "layer_id", QgsMapLayerProxyModel.Filter.LineLayer
        )
        self.gpx_button = QPushButton(self.tr("Open GPX track…"))
        self.gpx_button.clicked.connect(self._open_gpx)
        self.zoom_button = QPushButton(self.tr("Zoom to route"))
        self.zoom_button.clicked.connect(self.controller.zoom_to_route)
        form.addRow(self._buttons(self.gpx_button, self.zoom_button))
        self.speed = self._slider(
            form, self.tr("Speed"), "speed", 1, 1000, 1, 0, " m/s", True,
            self.tr("Speed over the ground. Choosing an aircraft sets it, until you change it."),
        )  # fmt: skip
        self.speed.changed = lambda v: self._set(speed=float(v), speed_manual=True)
        self._slider(
            form, self.tr("Round corners"), "corner", 0, 1000, 5, 0, " m", False,
            self.tr("How far before a corner the turn starts. At 0 the line is followed exactly."),
        )  # fmt: skip
        self.height_mode = self._choice(
            form,
            self.tr("Heights"),
            "height_mode",
            (
                ("auto", self.tr("Automatic")),
                ("ground", self.tr("Above the ground")),
                ("z", self.tr("Z values of the line")),
            ),
            self.tr(
                "Automatic flies at the heights of the line. Without them, or when they are "
                "just the ground, it stays on the ground."
            ),
        )
        self.above = self._slider(
            form, self.tr("Above ground"), "above_ground", 0, 2000, 5, 0, " m"
        )
        self.z_scale = self._slider(form, self.tr("Z scale"), "z_scale", 0, 10, 0.1, 2, " ×")
        self.z_offset = self._slider(
            form, self.tr("Z offset"), "z_offset", -1000, 5000, 10, 0, " m"
        )
        self.route_form = form

    def _plan(self):
        form = self._group(self.tr("Flight plan"))
        self.plan_button = QPushButton(self.tr("Plan flight"))
        self.plan_button.setCheckable(True)
        self.plan_button.setIcon(QgsApplication.getThemeIcon("/mActionCapturePoint.svg"))
        self.plan_button.clicked.connect(self._toggle_plan)
        self.undo_button = QPushButton(self.tr("Undo last point"))
        self.undo_button.clicked.connect(self.controller.undo_plan_point)
        self.clear_button = QPushButton(self.tr("Clear"))
        self.clear_button.clicked.connect(self._clear_plan)
        form.addRow(self._buttons(self.plan_button, self.undo_button, self.clear_button))
        self.plan_note = QLabel()
        self.plan_note.setWordWrap(True)
        form.addRow(self.plan_note)
        holder = QWidget()
        self.plan_form = QFormLayout(holder)
        self.plan_form.setContentsMargins(0, 0, 0, 0)
        self.plan_mode = QComboBox()
        self.plan_mode.addItem(self.tr("Above ground"), "agl")
        self.plan_mode.addItem(self.tr("Fixed altitude"), "msl")
        self.plan_mode.activated.connect(
            lambda _: self.controller.change_plan(mode=self.plan_mode.currentData())
        )
        self.plan_form.addRow(self.tr("Height from"), self.plan_mode)
        self.plan_boxes = {}
        for key, label, high, step in (
            ("height", self.tr("Height"), flightplan.HEIGHT_MAX_M, 10),
            ("takeoff", self.tr("Take-off distance"), flightplan.MAX_DISTANCE_M, 50),
            ("landing", self.tr("Landing distance"), flightplan.MAX_DISTANCE_M, 50),
            ("transition", self.tr("Transition distance"), flightplan.MAX_DISTANCE_M, 50),
        ):
            box = QDoubleSpinBox()
            box.setRange(flightplan.HEIGHT_MIN_M if key == "height" else 0, high)
            box.setSingleStep(step)
            box.setDecimals(0)
            box.setSuffix(" m")
            box.setKeyboardTracking(False)
            box.valueChanged.connect(
                lambda v, k=key: (
                    None if self.loading else self.controller.change_plan(**{k: float(v)})
                )
            )
            self.plan_boxes[key] = box
            self.plan_form.addRow(label, box)
        self.stretch_column = QVBoxLayout()
        self.stretch_column.setContentsMargins(0, 0, 0, 0)
        self.plan_form.addRow(QLabel(self.tr("Height by distance")))
        self.plan_form.addRow(self.stretch_column)
        self.add_stretch = QPushButton(self.tr("Add stretch"))
        self.add_stretch.clicked.connect(self._add_stretch)
        self.plan_form.addRow(self.add_stretch)
        self.coverage = QLabel()
        self.coverage.setWordWrap(True)
        self.plan_form.addRow(self.coverage)
        form.addRow(holder)
        self.plan_options = holder

    def _marker(self):
        form = self._group(self.tr("Marker"))
        self._choice(
            form,
            self.tr("Marker"),
            "marker",
            (
                ("model", self.tr("3D aircraft")),
                ("arrow", self.tr("Arrow (heading)")),
                ("point", self.tr("Point")),
                ("none", self.tr("None")),
            ),
        )
        self.aircraft = self._choice(
            form,
            self.tr("Aircraft"),
            "aircraft",
            (
                ("drone", self.tr("Drone")),
                ("plane", self.tr("Plane")),
                ("helicopter", self.tr("Helicopter")),
                ("custom", self.tr("Custom (.glb or .gltf)")),
            ),
        )
        self.model_path = QLineEdit()
        self.model_path.setPlaceholderText(self.tr("File or https:// link"))
        self.model_path.editingFinished.connect(
            lambda: self._set(model_path=self.model_path.text())
        )
        self.show_functions.append(
            lambda s: (
                None if self.model_path.hasFocus() else self.model_path.setText(s["model_path"])
            )
        )
        browse = QToolButton()
        browse.setText("…")
        browse.setToolTip(self.tr("Choose a model file"))
        browse.clicked.connect(self._choose_model)
        self.model_row = self._buttons(self.model_path, browse)
        form.addRow(self.tr("Model"), self.model_row)
        self.model_scale = self._slider(
            form, self.tr("Size"), "model_scale", 0.25, 4, 0.05, 2, " ×", True
        )
        self.custom_scale = self._slider(
            form, self.tr("Size"), "model_scale", 0.01, 100, 0.01, 2, " ×", True
        )
        self.nose = self._slider(form, self.tr("Nose direction"), "nose", -180, 180, 5, 0, "°")
        self.bank = self._check(
            form, self.tr("Bank in turns"), "bank", self.tr("Lean the aircraft into corners.")
        )
        self.color = QgsColorButton()
        self.color.setAllowOpacity(False)
        self.color.colorChanged.connect(lambda c: self._set(color=c.name()))
        self.show_functions.append(lambda s: self.color.setColor(QColor(s["color"])))
        form.addRow(self.tr("Colour"), self.color)
        self._check(form, self.tr("Trail"), "trail", self.tr("Draw the part already flown."))
        self._check(
            form, self.tr("Show the whole route in 3D"), "route_line",
            self.tr("A thin white line at the height of the flight."),
        )  # fmt: skip
        self.marker_form = form

    def _camera(self):
        form = self._group(self.tr("Camera"))
        self.follow = self._check(form, self.tr("Follow the marker"), "follow")
        self.view = self._choice(
            form,
            self.tr("View"),
            "view",
            (
                ("chase", self.tr("Chase")),
                ("birdseye", self.tr("Bird's eye")),
                ("left", self.tr("Left side")),
                ("right", self.tr("Right side")),
                ("front", self.tr("Front")),
                ("orbit", self.tr("Orbit")),
                ("sweep", self.tr("Sweep")),
                ("pilot", self.tr("Pilot")),
            ),
        )
        self.pitch = self._slider(form, self.tr("Pitch"), "follow_pitch", 0, 85, 1, 0, "°")
        self.zoom = self._slider(form, self.tr("Zoom"), "follow_zoom", 1, 22, 0.1, 1, "")
        self.rotate = self._check(form, self.tr("Rotate to heading"), "follow_rotate")
        self.camera_note = self._note(form)
        self.camera_form = form

    def _map(self):
        form = self._group(self.tr("Map and terrain"), True)
        self.basemap = QComboBox()
        for basemap in basemaps.BASEMAPS:
            text = basemap.name + (self.tr(" · own key") if basemap.key_kind else "")
            self.basemap.addItem(text, basemap.key)
            self.basemap.setItemData(
                self.basemap.count() - 1, basemap.note, Qt.ItemDataRole.ToolTipRole
            )
        add = QPushButton(self.tr("Add"))
        add.clicked.connect(self._add_basemap)
        form.addRow(self.tr("Background"), self._buttons(self.basemap, add))
        self._choice(
            form,
            self.tr("Terrain"),
            "terrain",
            (
                ("online", self.tr("Online, whole world")),
                ("layer", self.tr("Elevation layer")),
                ("flat", self.tr("Flat")),
            ),
        )
        self.terrain_layer = self._layer_box(
            form,
            self.tr("Elevation"),
            "terrain_layer",
            QgsMapLayerProxyModel.Filter.RasterLayer,
        )
        self._slider(
            form, self.tr("Exaggeration"), "exaggeration", 0.5, 5, 0.1, 1, " ×", False,
            self.tr("Stretches the mountains and the flight by the same amount."),
        )  # fmt: skip
        self.map_form = form

    def _sun(self):
        form = self._group(self.tr("Sunlight"), True)
        self._check(form, self.tr("Light by time of day"), "sun")
        self.sun_date = QDateEdit()
        self.sun_date.setCalendarPopup(True)
        self.sun_date.setDisplayFormat("d MMM yyyy")
        self.sun_date.dateChanged.connect(lambda d: self._set(sun_date=d.toString("yyyy-MM-dd")))
        self.show_functions.append(
            lambda s: self.sun_date.setDate(QDate.fromString(s["sun_date"], "yyyy-MM-dd"))
        )
        form.addRow(self.tr("Date"), self.sun_date)
        self.sun_times = []
        for key, label in (
            ("sun_start", self.tr("Time at the start")),
            ("sun_end", self.tr("Time at the end")),
        ):
            box = QTimeEdit()
            box.setDisplayFormat("HH:mm")
            box.timeChanged.connect(lambda t, k=key: self._set(**{k: t.hour() + t.minute() / 60}))
            box.setToolTip(self.tr("Sun time at the route: at 12:00 the sun is highest."))
            self.show_functions.append(
                lambda s, b=box, k=key: b.setTime(
                    QTime(0, 0).addSecs(min(86340, int(round(s[k] * 60)) * 60))
                )
            )
            form.addRow(label, box)
            self.sun_times.append(box)
        self._check(
            form, self.tr("Shadows in the saved video"), "shadows",
            self.tr("QGIS lets plugins turn on shadows only in pictures, not in its 3D window."),
        )  # fmt: skip

    def _extras(self):
        form = self._group(self.tr("On the picture"), True)
        self._text(form, self.tr("Title"), "title", self.tr("Shown at the top"))
        self._check(form, self.tr("Height profile"), "profile")
        self._check(
            form, self.tr("Place names as you pass"), "places",
            self.tr("Names come up shortly before the marker reaches them."),
        )  # fmt: skip
        self.places_layer = self._layer_box(
            form, self.tr("Places"), "places_layer", QgsMapLayerProxyModel.Filter.PointLayer
        )
        self.places_field = QgsFieldComboBox()
        self.places_field.fieldChanged.connect(lambda name: self._set(places_field=name))
        form.addRow(self.tr("Name field"), self.places_field)
        self._slider(
            form, self.tr("Within"), "places_reach", 100, 50000, 100, 0, " m", True,
            self.tr("How far from the route a place may be."),
        )  # fmt: skip
        download = QPushButton(self.tr("Get names from OpenStreetMap"))
        download.setToolTip(self.tr("Sends the route to the public Overpass service."))
        download.clicked.connect(self.controller.download_places)
        form.addRow(download)
        self._text(form, self.tr("Extra credit"), "credit", self.tr("Added to the map credits"))

    def _video(self):
        form = self._group(self.tr("Save video"))
        self.format = self._choice(
            form,
            self.tr("Save as"),
            "format",
            (
                ("mp4", self.tr("MP4 video")),
                ("pptx", self.tr("PowerPoint slide")),
                ("avi", self.tr("AVI video (needs no FFmpeg)")),
                ("png", self.tr("PNG pictures")),
            ),
        )
        self.shape = self._choice(
            form,
            self.tr("Shape"),
            "shape",
            (
                ("wide", self.tr("Widescreen 16:9")),
                ("vertical", self.tr("Vertical 9:16 (Reels, Shorts)")),
                ("portrait", self.tr("Portrait 4:5 (Instagram post)")),
                ("square", self.tr("Square 1:1")),
            ),
        )
        self._choice(
            form,
            self.tr("Resolution"),
            "resolution",
            (
                ("1080p", "1080p"),
                ("720p", "720p"),
                ("480p", "480p"),
                ("360p", "360p"),
                ("180p", "180p"),
                ("2160p", "4K (2160p)"),
                ("screen", self.tr("Screen")),
            ),
        )
        self._choice(
            form,
            self.tr("Frame rate"),
            "fps",
            [(fps, self.tr("%d fps") % fps) for fps in FRAME_RATES],
        )
        self._choice(
            form,
            self.tr("Picture"),
            "video_view",
            (("3d", self.tr("3D view")), ("2d", self.tr("Flat map"))),
        )
        self.length = QLabel()
        self.length.setWordWrap(True)
        form.addRow(self.length)
        self.ffmpeg_note = QLabel()
        self.ffmpeg_note.setWordWrap(True)
        get = QPushButton(self.tr("Get FFmpeg"))
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(FFMPEG_PAGE)))
        choose = QPushButton(self.tr("Choose ffmpeg…"))
        choose.clicked.connect(self._choose_ffmpeg)
        self.ffmpeg_buttons = self._buttons(get, choose)
        form.addRow(self.ffmpeg_note)
        form.addRow(self.ffmpeg_buttons)
        self.save_button = QPushButton(self.tr("Save…"))
        self.save_button.setIcon(QgsApplication.getThemeIcon("/mActionFileSaveAs.svg"))
        self.save_button.clicked.connect(self._save)
        form.addRow(self.save_button)
        self.bar = QProgressBar()
        self.stop_button = QPushButton(self.tr("Stop"))
        self.stop_button.clicked.connect(self.controller.stop_export)
        self.export_row = self._buttons(self.bar, self.stop_button)
        self.export_row.setVisible(False)
        form.addRow(self.export_row)
        self.video_form = form
        self._check_ffmpeg()

    # -- showing ------------------------------------------------------------------

    def show_settings(self):
        s = self.controller.settings
        self.loading = True
        try:
            for show in self.show_functions:
                show(s)
            self._show_plan(s["plan"])
            places = QgsProject.instance().mapLayer(s["places_layer"])
            if self.places_field.layer() is not places:
                self.places_field.setLayer(places)
            if places is not None:
                from .places import name_field

                self.places_field.setField(s["places_field"] or name_field(places))
        finally:
            self.loading = False
        model, custom = s["marker"] == "model", s["aircraft"] == "custom"
        for widget, visible in (
            (self.aircraft, model),
            (self.model_row, model and custom),
            (self.model_scale, model and not custom),
            (self.custom_scale, model and custom),
            (self.nose, model and custom),
            (self.bank, model),
        ):
            self._row_visible(self.marker_form, widget, visible)
        follow, view = s["follow"], s["view"]
        for widget, visible in (
            (self.view, follow),
            (self.pitch, follow and view not in ("birdseye", "pilot")),
            (self.zoom, follow and view != "pilot"),
            (self.rotate, follow and view in ("chase", "birdseye")),
        ):
            self._row_visible(self.camera_form, widget, visible)
        self.camera_note.setText(
            self.tr("The map window is flat. Press 3D view to see pitch and height.")
        )
        self.camera_note.setVisible(follow and not self.controller.view3d.is_open)
        self._row_visible(self.map_form, self.terrain_layer, s["terrain"] == "layer")
        self._row_visible(self.video_form, self.shape, s["resolution"] != "screen")
        self._show_heights()
        self._show_length()
        self._check_ffmpeg()

    def _show_heights(self):
        s, track = self.controller.settings, self.controller.track
        planned = self.controller.is_plan(self.controller.route_layer())
        ground = s["height_mode"] == "ground" or (s["height_mode"] == "auto" and track.on_ground)
        self._row_visible(self.route_form, self.height_mode, not planned)
        self._row_visible(self.route_form, self.above, ground and not planned)
        self._row_visible(self.route_form, self.z_scale, not ground and not planned)
        self._row_visible(self.route_form, self.z_offset, not ground and not planned)

    def show_track(self):
        there = bool(self.controller.track)
        for widget in (self.play_button, self.progress, self.view_button, self.zoom_button):
            widget.setEnabled(there)
        self.strip.setVisible(there)
        if not there:
            self.status.setText(
                self.tr("Choose a line layer, open a GPX track, or press Plan flight.")
            )
        self._show_heights()
        self._show_length()
        self.show_playing(self.controller.playing)
        if there and self.controller.heights_missing:
            self.say(self.tr("No ground heights here: they are counted from sea level."), True)

    def show_state(self, state):
        self.loading = True
        self.progress.setValue(int(round(state.progress * 10000)))
        self.loading = False
        self.strip.state = state
        self.strip.update()
        track, flight = self.controller.track, self.controller.flight
        text = self.tr("%s of %s · height %d m · %d km/h") % (
            _format_distance(state.distance),
            _format_distance(track.total),
            round(state.height),
            round(flight.settings["speed"] * 3.6),
        )
        shown = visible_places(self.controller.places, state, flight, 1)
        if shown:
            text += " · " + shown[0][0].name
        self.status.setText(text)

    def show_playing(self, playing):
        self.play_button.setText(self.tr("Pause") if playing else self.tr("Play"))
        icon = (
            QStyle.StandardPixmap.SP_MediaPause if playing else QStyle.StandardPixmap.SP_MediaPlay
        )
        self.play_button.setIcon(self.style().standardIcon(icon))

    def _show_length(self):
        flight = self.controller.flight
        if not self.controller.track:
            self.length.setText("")
            return
        width, height = self.controller.video_size()
        self.length.setText(
            self.tr("About %d s, %d × %d pixels") % (round(flight.duration), width, height)
        )

    def _check_ffmpeg(self):
        missing = self.controller.settings["format"] in ("mp4", "pptx") and not encode.find_ffmpeg()
        self.ffmpeg_note.setVisible(missing)
        self.ffmpeg_buttons.setVisible(missing)
        if self.controller.settings["format"] == "pptx":
            note = self.tr("Without FFmpeg the slide gets a larger AVI video, for Windows only.")
        else:
            note = self.tr("MP4 needs the free program FFmpeg. AVI works without it.")
        self.ffmpeg_note.setText(note)

    def say(self, text, problem=False):
        bar, text = self.iface.messageBar(), html.escape(text)
        if problem:
            bar.pushWarning(self.tr("Route Animation 3D"), text)
        else:
            bar.pushInfo(self.tr("Route Animation 3D"), text)

    def ask_model(self, path):
        bar = self.iface.messageBar()
        text = self.tr("This project wants to load an aircraft from %s") % path
        item = bar.createMessage(self.tr("Route Animation 3D"), html.escape(text))
        button = QPushButton(self.tr("Load it"))
        button.clicked.connect(lambda: self.controller.load_model_anyway(path))
        button.clicked.connect(lambda: bar.popWidget(item))
        item.layout().addWidget(button)
        bar.pushWidget(item, Qgis.MessageLevel.Warning)

    # -- actions ------------------------------------------------------------------

    def _toggle_play(self):
        if self.controller.playing:
            self.controller.pause()
        else:
            self.controller.play()

    def _toggle_3d(self, on):
        if not on:
            self.controller.view3d.close()
            return
        if self.controller.project_in_degrees():
            answer = QMessageBox.question(
                self,
                self.tr("3D view"),
                self.tr(
                    "QGIS shows 3D only in a project measured in metres, and this one is in "
                    "degrees. Change the project to Web Mercator (EPSG:3857)? Your data stays "
                    "as it is."
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.view_button.setChecked(False)
                return
            from qgis.core import QgsCoordinateReferenceSystem

            QgsProject.instance().setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
            self.controller.zoom_to_route()
        self.controller.open_3d()
        self.view_button.setChecked(self.controller.view3d.is_open)
        self.show_settings()

    def _open_gpx(self):
        settings = QgsSettings()
        folder = settings.value("route_animation_3d/folder", "", str)
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Open GPX track"), folder, self.tr("GPX tracks (*.gpx *.GPX)")
        )
        if path:
            settings.setValue("route_animation_3d/folder", os.path.dirname(path))
            self.open_gpx_file(path)

    def open_gpx_file(self, path):
        try:
            layer = gpx.gpx_layer(path)
        except gpx.GpxError as error:
            self.say(str(error), True)
            return
        project = QgsProject.instance()
        crs = project.crs()
        project.addMapLayer(layer)
        # A first layer brings its degrees to the project, and QGIS has no 3D in degrees.
        if crs.isValid() and not crs.isGeographic():
            # QGIS does that a moment after the layer came.
            QTimer.singleShot(300, lambda: project.crs().isGeographic() and project.setCrs(crs))
        self.controller.set(layer_id=layer.id(), height_mode="auto")
        self.controller._load_route()
        self.controller.zoom_to_route()

    def _choose_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Choose a model"), "", self.tr("glTF models (*.glb *.gltf)")
        )
        if path:
            self._set(model_path=path)

    def _choose_ffmpeg(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Choose the ffmpeg program"))
        if path:
            QgsSettings().setValue(encode.FFMPEG_KEY, path)
            self._check_ffmpeg()

    def _add_basemap(self):
        basemap = basemaps.by_key(self.basemap.currentData())
        key = ""
        if basemap.key_kind:
            name = "Google Map Tiles API" if basemap.key_kind == "google" else "ArcGIS"
            saved = basemaps.has_key(basemap.key_kind)
            text = self.tr(
                "Your %s key. QGIS keeps it in its encrypted password store, and may ask you for "
                "the master password of that store. The key is not written into your project."
            )
            if saved:
                text += "\n" + self.tr("Leave this empty to use the key you saved before.")
            key, ok = QInputDialog.getText(
                self, basemap.name, text % name, QLineEdit.EchoMode.Password
            )
            if not ok or not (key.strip() or saved):
                return
            key = key.strip()
        try:
            basemaps.add_basemap(
                basemap.key,
                key,
                lambda layers: self.say(
                    self.tr("Added %s.") % basemap.name
                    + (" " + basemap.note if basemap.note else "")
                ),
                lambda text: self.say(text, True),
            )
        except basemaps.BasemapError as error:
            self.say(str(error), True)

    def _save(self):
        problem = self.controller.export_problem()
        if problem:
            self.say(problem, True)
            return
        kind = self.controller.settings["format"]
        names = {"mp4": "MP4", "pptx": "PowerPoint", "avi": "AVI", "png": "PNG"}
        settings = QgsSettings()
        folder = settings.value("route_animation_3d/save", os.path.expanduser("~"), str)
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Save video"),
            os.path.join(folder, "route." + kind),
            "%s (*.%s)" % (names[kind], kind),
        )
        if not path:
            return
        if not path.lower().endswith("." + kind):
            path += "." + kind
        settings.setValue("route_animation_3d/save", os.path.dirname(path))
        self.export_row.setVisible(True)
        self.save_button.setEnabled(False)
        self.bar.setValue(0)
        self.export_started = time.monotonic()
        self.controller.start_export(path)

    def show_export(self, frame, frames):
        self.bar.setMaximum(frames)
        self.bar.setValue(frame)
        left = (time.monotonic() - self.export_started) / max(1, frame) * (frames - frame)
        if frame > 10:
            self.bar.setFormat(self.tr("%p% · {}:{:02d} left").format(*divmod(int(left), 60)))
        else:
            self.bar.setFormat("%p%")

    def export_ended(self, path, problem):
        self.export_row.setVisible(False)
        self.save_button.setEnabled(True)
        if path:
            folder = QUrl.fromLocalFile(os.path.dirname(path)).toString()
            self.iface.messageBar().pushSuccess(
                self.tr("Route Animation 3D"),
                self.tr('Saved %s. <a href="%s">Open folder</a>')
                % (html.escape(os.path.basename(path)), html.escape(folder)),
            )
        elif problem:
            self.say(problem, True)

    # -- flight plan --------------------------------------------------------------

    def _toggle_plan(self, on):
        canvas = self.iface.mapCanvas()
        if on:
            canvas.setMapTool(self.tool)
        else:
            canvas.unsetMapTool(self.tool)
        self._show_plan(self.controller.settings["plan"])

    def _clear_plan(self):
        self.controller.clear_plan()

    def _show_plan(self, plan):
        planning = self.plan_button.isChecked()
        points = plan["points"] if plan else []
        self.plan_button.setText(self.tr("Finish") if planning else self.tr("Plan flight"))
        self.undo_button.setEnabled(bool(points))
        self.clear_button.setEnabled(bool(points))
        self.plan_options.setVisible(plan is not None)
        total = 0.0
        if len(points) > 1:
            total = sum(flightplan.haversine(a, b) for a, b in zip(points, points[1:]))
        if len(points) == 1:
            note = self.tr("A set. Click B.")
        elif points:
            note = self.tr("%d points, %.1f km") % (len(points), total / 1000)
        else:
            note = self.tr("Press Plan flight, then click the map to add A, B and stops.")
        self.plan_note.setText(note)
        if plan is None:
            return
        self.plan_mode.setCurrentIndex(self.plan_mode.findData(plan["mode"]))
        for key, box in self.plan_boxes.items():
            box.blockSignals(True)
            box.setValue(plan[key])
            box.blockSignals(False)
        self._show_stretches(plan, total)

    def _show_stretches(self, plan, total):
        segments = plan["segments"]
        while len(self.stretches) > len(segments):
            self.stretches.pop()[0].deleteLater()
        while len(self.stretches) < len(segments):
            self._new_stretch_row()
        for (_, length, height), segment in zip(self.stretches, segments):
            for box, value in ((length, segment["length"] / 1000), (height, segment["height"])):
                box.blockSignals(True)
                box.setValue(value)
                box.blockSignals(False)
        self.plan_boxes["height"].setEnabled(not segments)
        self.add_stretch.setEnabled(len(segments) < flightplan.MAX_SEGMENTS)
        covered = sum(s["length"] for s in segments)
        self.coverage.setVisible(bool(segments))
        self.coverage.setText(
            self.tr("Stretches cover %.1f of %.1f km. After that the last height holds.")
            % (min(covered, total) / 1000, total / 1000)
        )

    def _new_stretch_row(self):
        index = len(self.stretches)
        length, height = QDoubleSpinBox(), QDoubleSpinBox()
        length.setRange(0.1, flightplan.MAX_DISTANCE_M / 1000)
        length.setDecimals(1)
        length.setSuffix(" km")
        length.setAccessibleName(self.tr("Stretch length"))
        height.setRange(flightplan.HEIGHT_MIN_M, flightplan.HEIGHT_MAX_M)
        height.setDecimals(0)
        height.setSingleStep(10)
        height.setSuffix(" m")
        height.setAccessibleName(self.tr("Stretch height"))
        for box in (length, height):
            box.setKeyboardTracking(False)
        length.valueChanged.connect(lambda v: self._edit_stretch(index, length=v * 1000))
        height.valueChanged.connect(lambda v: self._edit_stretch(index, height=v))
        remove = QToolButton()
        remove.setIcon(QgsApplication.getThemeIcon("/mActionRemove.svg"))
        remove.setToolTip(self.tr("Remove this stretch"))
        remove.clicked.connect(lambda: self._remove_stretch(index))
        row = self._buttons(length, height, remove)
        self.stretch_column.addWidget(row)
        self.stretches.append((row, length, height))

    def _add_stretch(self):
        plan = self.controller.settings["plan"]
        height = plan["segments"][-1]["height"] if plan["segments"] else plan["height"]
        new = {"length": 1000.0, "height": height}
        self.controller.change_plan(segments=plan["segments"] + [new])

    def _edit_stretch(self, index, **change):
        segments = list(self.controller.settings["plan"]["segments"])
        segments[index] = {**segments[index], **change}
        self.controller.change_plan(segments=segments)

    def _remove_stretch(self, index):
        segments = list(self.controller.settings["plan"]["segments"])
        del segments[index]
        self.controller.change_plan(segments=segments)

    def shut_down(self):
        self.iface.mapCanvas().unsetMapTool(self.tool)
