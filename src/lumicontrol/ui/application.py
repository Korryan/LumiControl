"""LumiControl UI: creates the tray, panel and settings on top of a core."""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ..core.runtime import Core
from ..core.storage import data_dir
from ..services import startup_manager, updater
from ..services.credential_manager import CredentialManager
from ..services.hotkey_manager import HotkeyManager
from ..services.logging_setup import configure_logging
from ..services.single_instance import SingleInstance
from . import icons, styles
from .controller import Controller
from .quick_panel import QuickPanel
from .settings_window import SettingsWindow
from .tray import Tray
from .windows_events import WindowsEvents

log = logging.getLogger(__name__)


class Ui(QObject):
    _show_requested = Signal()

    def __init__(self, app: QApplication, core: Core, credentials: CredentialManager) -> None:
        super().__init__()
        self.app, self.core = app, core
        self.controller = Controller(core, credentials)
        styles.apply_theme(app, self.controller.settings.theme)
        self.panel = QuickPanel(self.controller)
        self.tray = Tray(self.controller)
        self._settings: SettingsWindow | None = None
        self.tray.panel_requested.connect(lambda: self.panel.toggle(self.tray.icon.geometry()))
        self.tray.settings_requested.connect(self.open_settings)
        self.tray.update_requested.connect(self.check_for_update)
        self.tray.quit_requested.connect(app.quit)
        self.panel.settings_requested.connect(self.open_settings)
        self.panel.new_profile_requested.connect(lambda: self._open_profile(None))
        self.panel.edit_profile_requested.connect(self._open_profile)
        self._show_requested.connect(self.show_panel)
        self._hotkeys: HotkeyManager | None = None
        self.events = WindowsEvents(self._system_event, lambda number: self._hotkeys and self._hotkeys.handle(number))
        app.installNativeEventFilter(self.events)
        self._hotkeys = HotkeyManager(self.events.hwnd, self._hotkey)
        self._hotkeys.apply(self.controller.settings.hotkeys)
        app.styleHints().colorSchemeChanged.connect(lambda _s: self._retheme())

    def show_panel(self) -> None:
        self.tray.ensure_shown()
        self.panel.open(self.tray.icon.geometry())

    def open_settings(self, page: str = "") -> None:
        if self._settings is None:      # built on first use, keeps the start fast
            self._settings = SettingsWindow(self.controller)
            self._settings.setWindowIcon(self.app.windowIcon())
            self._settings.quit_requested.connect(self.app.quit)
            self._settings.theme_changed.connect(self._retheme)
            self._settings.hotkeys_changed.connect(self._apply_hotkeys)
            self._settings.logging_changed.connect(self._apply_logging)
        styles.style_window(self._settings)
        self._settings.open_page(page)

    def check_for_update(self) -> None:
        self.open_settings("about")
        self._settings.updates.check()

    def _open_profile(self, profile_id: str | None) -> None:
        self.open_settings("profiles")
        self._settings.edit_profile(profile_id)

    def _apply_logging(self) -> None:
        configure_logging(data_dir(self.controller.manager.mock), self.controller.settings.logging_enabled)

    def _apply_hotkeys(self) -> None:
        failed = self._hotkeys.apply(self.controller.settings.hotkeys)
        if self._settings:
            self._settings.show_hotkey_failures(failed)

    def _retheme(self) -> None:
        styles.apply_theme(self.app, self.controller.settings.theme)
        self.tray.refresh(self.controller.snapshot)
        self.panel.show_snapshot(self.controller.snapshot)

    def _hotkey(self, action: str) -> None:
        manager, do = self.controller.manager, self.controller.do
        if action == "panel":
            self.panel.toggle(self.tray.icon.geometry())
        elif action == "toggle":
            do(manager.toggle_all)
        elif action in ("brighter", "dimmer"):
            do(manager.step_brightness, 10 if action == "brighter" else -10)
        elif action == "next_profile":
            do(manager.next_profile)

    def _system_event(self, event: str) -> None:
        """All of these reactions are opt-in."""
        manager, settings, do = self.controller.manager, self.controller.settings, self.controller.do
        log.info("System event: %s", event)
        if event == "sleep" and settings.off_on_sleep:
            self._blackout_now("sleep", 1.5)
        elif event == "wake":
            do(manager.after_wake)
        elif event == "lock" and settings.off_on_lock:
            do(manager.start_blackout, "lock")
        elif event == "unlock":
            do(manager.end_blackout, "lock", settings.restore_on_unlock)
        elif event == "shutdown":
            if settings.off_on_shutdown:
                self._blackout_now("shutdown", 2.5)
            else:
                self.core.stop(2)
        elif event == "shutdown_cancelled":
            do(manager.end_blackout, "shutdown", True)

    def _blackout_now(self, reason: str, timeout: float) -> None:
        """Windows continues as soon as this returns, hence the short wait."""
        try:
            self.core.run(self.controller.manager.blackout_and_flush(reason, timeout)).result(timeout + .5)
        except Exception as error:
            log.warning("Blackout before %s did not finish (%s)", reason, type(error).__name__)

    def close(self) -> None:
        self.controller.manager.listeners.clear()
        self._hotkeys.clear()
        self.tray.icon.hide()


def _repair_autostart() -> None:
    try:
        if startup_manager.repair():
            log.info("Automatic start was missing or pointed to another folder; registered again")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        log.warning("Automatic start could not be checked (%s)", type(error).__name__)


def run_ui(core: Core, credentials: CredentialManager, instance: SingleInstance, *, show_panel: bool,
           by_windows: bool = False) -> int:
    app = QApplication(sys.argv[:1])
    app.setApplicationName("LumiControl")
    app.setQuitOnLastWindowClosed(False)
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 256):
        icon.addPixmap(icons.app_pixmap(size))
    app.setWindowIcon(icon)
    ui = Ui(app, core, credentials)
    instance.listen(ui._show_requested.emit)
    settings = ui.controller.settings
    if by_windows:
        settings.last_autostart = datetime.now().isoformat(timespec="minutes")
        ui.controller.save_settings()
    if settings.autostart and getattr(sys, "frozen", False) and not core.manager.mock:
        threading.Thread(target=_repair_autostart, name="autostart-check", daemon=True).start()
    threading.Thread(target=updater.clean_up, name="update-cleanup", daemon=True).start()
    if show_panel:
        QTimer.singleShot(150, ui.show_panel)
    code = app.exec()
    ui.close()
    return code
