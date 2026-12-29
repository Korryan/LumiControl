"""System tray icon and its context menu."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..core.lighting_state import Connection, Snapshot
from . import icons
from .controller import Controller
from .styles import current, taskbar_is_light


class Tray(QObject):
    panel_requested = Signal()
    settings_requested = Signal(str)
    quit_requested = Signal()

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self._controller = controller
        self.icon = QSystemTrayIcon()
        self.menu = QMenu()
        manager = controller.manager
        self.menu.addAction("Zapnout všechna světla", lambda: controller.do(manager.set_all_power, True))
        self.menu.addAction("Vypnout všechna světla", lambda: controller.do(manager.set_all_power, False))
        self.menu.addSeparator()
        self._profiles = self.menu.addMenu("Profily")
        self._profiles.aboutToShow.connect(self._fill_profiles)
        self.menu.addAction("Nastavení", lambda: self.settings_requested.emit(""))
        self.menu.addAction("Znovu připojit zařízení", lambda: controller.do(manager.reconnect))
        self.menu.addSeparator()
        self.menu.addAction("Ukončit", self.quit_requested.emit)
        self._fill_profiles()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self._last: tuple = ()
        controller.snapshot_changed.connect(self.refresh)
        self.refresh(controller.snapshot)
        self.icon.show()

    def _fill_profiles(self) -> None:
        self._profiles.clear()
        for profile in self._controller.profiles.profiles:
            action = self._profiles.addAction(
                icons.icon(profile.icon, current().text), profile.name,
                lambda pid=profile.id: self._controller.do(self._controller.manager.activate_profile, pid))
            action.setCheckable(True)
            action.setChecked(profile.id == self._controller.snapshot.active_profile)

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.panel_requested.emit()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self._controller.do(self._controller.manager.toggle_all)

    def refresh(self, snapshot: Snapshot) -> None:
        on, light = snapshot.any_on, taskbar_is_light()
        problems = [s for s in snapshot.status.values()
                    if s.connection in (Connection.DISCONNECTED, Connection.AUTH_FAILED)]
        key = (on, light, len(problems), snapshot.mock)
        if key == self._last:
            return
        self._last = key
        base = "#1B1B1B" if light else "#FFFFFF"
        self.icon.setIcon(icons.icon("bulb", base if on else "#8A8A8A"))
        text = "LumiControl" + (" – simulace" if snapshot.mock else "") + (" – světla zapnutá" if on else " – světla vypnutá")
        self.icon.setToolTip(text + ("\nNěkteré zařízení není připojené" if problems else ""))
