"""System tray icon and its context menu."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..core.lighting_state import Connection, Snapshot
from ..services import tray_presence
from . import icons
from .controller import Controller
from .styles import current, taskbar_is_light

log = logging.getLogger(__name__)

CHECK_MS = 2000
CHECKS = 90         # three minutes; a later restart of the taskbar is handled by Qt


class Tray(QObject):
    panel_requested = Signal()
    settings_requested = Signal(str)
    update_requested = Signal()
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
        self.menu.addAction("Zkontrolovat aktualizace", self.update_requested.emit)
        self.menu.addSeparator()
        self.menu.addAction("Ukončit", self.quit_requested.emit)
        self._fill_profiles()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self._last: tuple = ()
        controller.snapshot_changed.connect(self.refresh)
        self.refresh(controller.snapshot)
        self.icon.show()
        self._checks = CHECKS
        self._timer = QTimer(self, interval=CHECK_MS)
        self._timer.timeout.connect(self._check_again)
        self._timer.start()

    def _check_again(self) -> None:
        self._checks -= 1
        if self._checks <= 0:
            self._timer.stop()
        self.ensure_shown()

    def ensure_shown(self) -> None:
        """Add the icon again if the taskbar was not ready for it, e.g. right after sign-in."""
        if not tray_presence.icon_registered():
            log.info("Tray icon was missing, adding it again")
            self.icon.hide()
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
