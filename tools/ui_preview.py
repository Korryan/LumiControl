"""Render the mock UI to PNG files for visual review: python tools/ui_preview.py OUT_DIR"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["LUMICONTROL_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from lumicontrol.app import build_core  # noqa: E402
from lumicontrol.core.lighting_state import Group  # noqa: E402
from lumicontrol.services.credential_manager import CredentialManager  # noqa: E402
from lumicontrol.ui import styles  # noqa: E402
from lumicontrol.ui.controller import Controller  # noqa: E402
from lumicontrol.ui.profile_editor import ProfileEditor  # noqa: E402
from lumicontrol.ui.quick_panel import QuickPanel  # noqa: E402
from lumicontrol.ui.settings_window import SettingsWindow  # noqa: E402

out = Path(sys.argv[1])
part = sys.argv[2] if len(sys.argv) > 2 else "all"      # "panel" and "settings" can run in parallel
out.mkdir(parents=True, exist_ok=True)
app = QApplication([])
credentials = CredentialManager()
core = build_core(True, credentials, time.monotonic())
core.start()


def spin(seconds: float = .5) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)


controller = Controller(core, credentials)
styles.apply_theme(app, "dark")
controller.do(core.manager.activate_profile, "gaming")
spin(1)
if part in ("all", "panel"):
    panel = QuickPanel(controller)
    panel.keep_open = True
    panel.open()
    spin()
    panel.grab().save(str(out / "panel.png"))
    core.manager.runtimes[1].adapter.failing = True
    panel._toggle_picker()
    panel.cards[Group.PC].toggle_details()
    spin(2.5)
    panel.grab().save(str(out / "panel_open.png"))
    styles.apply_theme(app, "light")
    panel.show_snapshot(controller.snapshot)
    panel._toggle_picker()
    panel.cards[Group.PC].toggle_details()
    spin()
    panel.grab().save(str(out / "panel_light.png"))
if part in ("all", "settings"):
    styles.apply_theme(app, "dark")
    window = SettingsWindow(controller)
    for key, _title, _icon in SettingsWindow.PAGES:
        window.open_page(key)
        spin(.25)
        window.grab().save(str(out / f"settings_{key}.png"))
    editor = ProfileEditor(controller, controller.profiles.profiles[2])
    editor.show()
    spin(.2)
    editor.grab().save(str(out / "editor.png"))
controller.manager.listeners.clear()
core.stop()
