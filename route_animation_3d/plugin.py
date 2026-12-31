# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adds the button and the panel to QGIS."""

import os

from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtGui import QAction, QIcon


class RouteAnimation3D:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.panel = None
        self.controller = None

    @staticmethod
    def tr(text):
        return QCoreApplication.translate("RouteAnimation3D", text)

    def initGui(self):
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icons", "icon.svg"))
        self.action = QAction(icon, self.tr("Route Animation 3D"), self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self.show_panel)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToVectorMenu(self.tr("Route Animation 3D"), self.action)

    def show_panel(self, on=True):
        if self.panel is None:
            from .controller import Controller
            from .panel import Panel

            self.controller = Controller(self.iface)
            self.panel = Panel(self.controller, self.iface)
            self.panel.visibilityChanged.connect(self._visibility)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
            self.controller.start()
        self.panel.setUserVisible(on)

    def _visibility(self, visible):
        self.action.setChecked(self.panel.isUserVisible())

    def unload(self):
        if self.panel is not None:
            self.panel.shut_down()
            self.controller.shut_down()
            self.iface.removeDockWidget(self.panel)
            self.panel.deleteLater()
            self.panel = self.controller = None
        self.iface.removePluginVectorMenu(self.tr("Route Animation 3D"), self.action)
        self.iface.removeToolBarIcon(self.action)
        self.action.deleteLater()
        self.action = None
