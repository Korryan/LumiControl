from dataclasses import replace
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from conftest import until
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from lumicontrol.core.color import RGB
from lumicontrol.core.effects import Effect
from lumicontrol.core.lighting_state import Capabilities, Connection, DeviceInfo, Group, Support, Target, WHITE
from lumicontrol.core.settings_manager import Settings
from lumicontrol.devices.dynamic_lighting import DynamicLightingAdapter
from lumicontrol.services import startup_manager
from lumicontrol.services.compatibility import build_rows, to_text
from lumicontrol.services.hotkey_manager import parse_shortcut
from lumicontrol.services.single_instance import SingleInstance
from lumicontrol.services.usb_inventory import UsbInput
from lumicontrol.ui.quick_panel import popup_position
from lumicontrol.ui.windows_events import classify


def test_shortcuts():
    assert parse_shortcut("Ctrl+Alt+L") == (0x3, ord("L"))
    assert parse_shortcut("Meta+F12") == (0x8, 0x7B)
    for bad in ("L", "Shift+A", "Ctrl+", "Ctrl+Ř", ""):
        with pytest.raises(ValueError):
            parse_shortcut(bad)


def test_windows_messages():
    assert classify(0x218, 4) == "sleep" and classify(0x218, 0x12) == "wake"
    assert classify(0x2B1, 7) == "lock" and classify(0x2B1, 8) == "unlock"
    assert classify(0x16, 1) == "shutdown" and classify(0x16, 0) == "shutdown_cancelled"
    assert classify(0x218, 0xA) is None and classify(0x200, 0) is None


SCREEN = QRect(0, 0, 1920, 1080)


@pytest.mark.parametrize("available, anchor", [
    (QRect(0, 0, 1920, 1032), QRect(1700, 1040, 24, 24)), (QRect(0, 48, 1920, 1032), QRect(1700, 10, 24, 24)),
    (QRect(48, 0, 1872, 1080), QRect(10, 1000, 24, 24)), (QRect(0, 0, 1872, 1080), QRect(1880, 1000, 24, 24)),
    (SCREEN, QRect(1910, 1070, 5, 5))])
def test_popup_stays_on_screen(available, anchor):
    spot = QRect(popup_position(SCREEN, available, anchor, 400, 500), QRect(0, 0, 400, 500).size())
    assert available.contains(spot)


def test_popup_on_second_monitor():
    screen, available = QRect(-1920, 0, 1920, 1080), QRect(-1920, 0, 1920, 1032)
    spot = popup_position(screen, available, QRect(-200, 1040, 24, 24), 400, 500)
    assert available.contains(QRect(spot, QRect(0, 0, 400, 500).size()))


def test_task_is_least_privilege_and_escaped():
    root = ElementTree.fromstring(startup_manager.task_xml("PC\\A&B", "C:\\x & y\\a.exe", "--startup").split("?>", 1)[1])
    text = {e.tag.split("}")[1]: e.text for e in root.iter()}
    assert text["RunLevel"] == "LeastPrivilege" and text["Command"] == "C:\\x & y\\a.exe" and text["UserId"] == "PC\\A&B"


def test_autostart_falls_back_to_run_key(monkeypatch):
    import winreg
    written = {}
    monkeypatch.setattr(startup_manager, "_schtasks", lambda *a: False)
    monkeypatch.setattr(winreg, "CreateKey", lambda *a: SimpleNamespace(__enter__=None) and _Key())
    monkeypatch.setattr(winreg, "SetValueEx", lambda _k, name, _r, _t, value: written.update({name: value}))
    assert startup_manager.enable() == "run"
    assert "--startup" in written["LumiControl"]


def test_moved_folder_is_registered_again(monkeypatch):
    here, calls = startup_manager.launch_command(), []
    monkeypatch.setattr(startup_manager, "enable", lambda: calls.append(1))
    for found, expected in ((here, False), (("C:\\old\\LumiControl.exe", "--startup"), True), (None, True)):
        monkeypatch.setattr(startup_manager, "registered", lambda value=found: value)
        assert startup_manager.repair() is expected
    assert len(calls) == 2


def test_registered_task_is_read_back():
    xml = startup_manager.task_xml("PC\\me", "C:\\x & y\\a.exe", "--startup")
    assert startup_manager.parse_task("\r\n" + xml) == ("C:\\x & y\\a.exe", "--startup")
    assert startup_manager.parse_task("ERROR") is None


class _Key:
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_single_instance():
    first, second = SingleInstance("LumiControl.Test"), SingleInstance("LumiControl.Test")
    assert first.is_first and not second.is_first


def test_compatibility_rows():
    board = DeviceInfo("b", "Board", Group.PC, "ASUS", "USB", "OpenRGB SDK", "0B05:19AF", caps=Capabilities(hardware_save=True))
    usb = [UsbInput("keyboard", "1234:5678", "Gaming Keyboard", ""), UsbInput("mouse", "0B05:19AF", "dup", "")]
    rows = build_rows([board], usb, ["b"])
    assert [r.support for r in rows] == [Support.FULL, Support.UNKNOWN]
    assert rows[0].tested and "Ano" in rows[0].storage
    assert "1234:5678" in to_text(rows)


async def test_dynamic_lighting_respects_availability():
    array = SimpleNamespace(lamp_array_kind=1, hardware_vendor_id=1, hardware_product_id=2, is_available=False,
                            is_connected=True, brightness_level=1.0, colors=[])
    array.set_color = array.colors.append

    async def found():
        return [("id", "Kb", array)]
    adapter = DynamicLightingAdapter(lambda: Settings(dynamic_lighting_enabled=True), found)
    info, = await adapter.connect()
    assert info.group is Group.KEYBOARD and info.support is Support.PARTIAL
    await adapter.apply({Group.KEYBOARD: Target(True, WHITE, 30)})
    assert not array.colors
    array.is_available = True
    await adapter.apply({Group.KEYBOARD: Target(True, WHITE, 30)})
    assert array.brightness_level == 0.3 and array.colors == [(255, 255, 255, 255)]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def no_vault():
    from lumicontrol.services.credential_manager import SecureStorageUnavailable
    raise SecureStorageUnavailable


def test_panel_drives_core(app):
    """Real widgets, real core thread, mock devices."""
    import time

    from lumicontrol.app import build_core
    from lumicontrol.services.credential_manager import CredentialManager
    from lumicontrol.ui import styles
    from lumicontrol.ui.controller import Controller
    from lumicontrol.ui.profile_editor import ProfileEditor
    from lumicontrol.ui.quick_panel import QuickPanel
    from lumicontrol.ui.settings_window import SettingsWindow
    core = build_core(True, CredentialManager(), time.monotonic())
    core.start()
    try:
        controller = Controller(core, CredentialManager())
        styles.apply_theme(app, "dark")
        panel = QuickPanel(controller)
        panel.keep_open = True
        panel.open(QRect(500, 500, 10, 10))

        def spin(condition):
            end = time.monotonic() + 4
            while not condition():
                assert time.monotonic() < end
                app.processEvents()
                time.sleep(0.005)
        spin(lambda: controller.snapshot.status[Group.TAPO].connection is Connection.CONNECTED)
        panel._slider.setValue(35)
        spin(lambda: all(g.brightness == 35 for g in controller.snapshot.groups.values()))
        panel.cards[Group.MOUSE].power.click()
        spin(lambda: not controller.snapshot.groups[Group.MOUSE].power)
        panel._master.click()
        spin(lambda: not controller.snapshot.any_on)
        # nothing is cut off at the right edge, even with long device names
        card = panel.cards[Group.PC]
        card.toggle_details()
        card._scope.addItem("ASUS PRIME B660M-A WIFI D4 with a very long product name", "x")
        app.processEvents()
        panel._fit()
        app.processEvents()
        assert panel._content.minimumSizeHint().width() <= panel._scroll.viewport().width()
        # tuning of one zone is stored under its key and can be reset
        card._scope.setCurrentIndex(card._scope.findData("mock-board/1"))
        card.tone.setValue(-30)
        assert controller.settings.tuning == {"mock-board/1": {"tone": -30, "level": 100}}
        card._scope.setCurrentIndex(0)
        assert card.tone.value() == 0
        card._scope.setCurrentIndex(card._scope.findData("mock-board/1"))
        assert card.tone.value() == -30
        card._reset_override()
        assert controller.settings.tuning == {} and card.tone.value() == 0
        assert panel._effect._speed_row.isHidden() and panel._effect._color_row.isHidden()
        # effect controls drive the core and the current look can be saved
        panel._effect.combo.setCurrentIndex(panel._effect.combo.findData("wave"))
        spin(lambda: controller.snapshot.effect is not None and controller.snapshot.effect.kind == "wave")
        panel._effect.speed.setValue(80)
        spin(lambda: controller.snapshot.groups[Group.TAPO].effect.seconds == 9)
        app.processEvents()
        assert panel._content.minimumSizeHint().width() <= panel._scroll.viewport().width()
        # own colours are chosen inside the panel and show at once, without a blocking window
        editor = panel._effect
        editor._add_color()
        spin(lambda: len(controller.snapshot.groups[Group.TAPO].effect.colors) == 2)
        assert not editor._editing.isHidden() and QApplication.activeModalWidget() is None
        editor._picker.wheel.changed.emit(RGB(1, 2, 3))
        spin(lambda: controller.snapshot.effect.colors[1] == RGB(1, 2, 3))
        assert editor._swatches[1].color == RGB(1, 2, 3)
        editor._add_color()
        spin(lambda: len(controller.snapshot.effect.colors) == 3)
        app.processEvents()
        assert panel._content.minimumSizeHint().width() <= panel._scroll.viewport().width()
        for left in (2, 0):
            editor._remove_color(0)
            spin(lambda n=left: len(controller.snapshot.effect.colors) == n)
        assert editor._editing.isHidden() and editor.combo.currentData() == "wave"
        custom = controller.profiles.get("custom")
        assert [a.text() for a in panel._save_menu().actions()][0] == "Do profilu Vlastní"
        panel._save_to(custom)
        spin(lambda: controller.snapshot.active_profile == "custom")
        assert controller.profiles.get("custom").groups[Group.TAPO].effect.seconds == 9
        # a colour of its own keeps a device out of the effect; the card says so and offers a way back
        controller.settings.openrgb_overrides = {"mock-ram": "#0000FF"}
        card.show_snapshot(controller.snapshot)
        assert "vlastní barvu" in card._program.text() and not card._join.isHidden()
        card._join.click()
        card.show_snapshot(controller.snapshot)
        assert not controller.settings.openrgb_overrides and card._join.isHidden() and card._program.isHidden()
        stored = SimpleNamespace(name="Keys", caps=Capabilities(modes=("Custom", "Static"), direct=False))
        assert "Režimy: Custom, Static" in card._program_hint(controller.snapshot.effect, [stored])
        two = Effect("cycle", 20, (RGB(0, 0, 255), RGB(255, 0, 0)))
        stored.caps = Capabilities(modes=("Color Wave", "Breathing"), mode_colors=(1, 1), direct=False)
        assert "Breathing" in card._program_hint(two, [stored]) and "první" in card._program_hint(two, [stored])
        stored.caps = replace(stored.caps, per_led=True)
        assert "zleva doprava" in card._program_hint(two, [stored])
        assert "zleva" not in card._program_hint(Effect("cycle", 20), [stored])
        # controls show the colours of the effect, not the plain colour hidden behind it
        controller.do(controller.manager.set_group, Group.TAPO, color=RGB(255, 255, 255), effect=two)
        spin(lambda: controller.snapshot.groups[Group.TAPO].effect == two)
        strip = panel.cards[Group.TAPO]
        strip.show_snapshot(controller.snapshot)
        assert [c.hue() for c in strip.slider._colors] == [240, 0] and strip.level._colors == strip.slider._colors
        editor = ProfileEditor(controller, controller.profiles.get("custom"))
        editor._accept()
        assert editor.profile == controller.profiles.get("custom"), "opening and saving changes nothing"
        window = SettingsWindow(controller)
        for key, _t, _i in SettingsWindow.PAGES:
            window.open_page(key)
        app.processEvents()
        # a stored login is visible even when the strip is not connected
        credentials = controller.credentials
        credentials._backend_factory = no_vault
        credentials._session = None
        window._show_account()
        assert "nejsou" in window._account.text() and not window._forget.isEnabled()
        credentials._session = ("a@b.cz", "tajne")
        window._show_account()
        assert "a@b.cz" in window._account.text() and "tajne" not in window._account.text()
        assert window._login_button.text() == "Změnit…" and window._forget.isEnabled()
        window.hide()
        panel.hide()
        controller.manager.listeners.clear()
    finally:
        core.stop()
    assert not core._thread.is_alive()


def test_source_has_no_forbidden_calls():
    """No telemetry-prone or shell-injection-prone constructs in the code base."""
    from pathlib import Path
    files = {p.name: p.read_text("utf-8") for p in (Path(__file__).parents[1] / "src").rglob("*.py") if p.name != "__init__.py"}
    updater = files["updater.py"]
    source = "\n".join(files.values())
    for forbidden in ("shell=True", "verify=False", "eval(", "requests.", "SetWindowsHookEx"):
        assert forbidden not in source
    assert [name for name, text in files.items() if "urllib.request" in text] == ["updater.py"], "only updates use the internet"
    addresses = {line.split('"')[1] for line in updater.splitlines() if '= "http' in line}
    assert len(addresses) == 2 and all("github.com/" in a and "/Korryan/LumiControl/releases/" in a for a in addresses)


def test_update_card(monkeypatch, tmp_path):
    from lumicontrol.services import updater
    from lumicontrol.ui.update_card import UpdateCard
    app = QApplication.instance() or QApplication([])
    release, started, quits = updater.Release("9.0.0", "", 1, ""), [], []
    monkeypatch.setattr(updater, "check", lambda: None)
    monkeypatch.setattr(updater, "install_dir", lambda: tmp_path)
    monkeypatch.setattr(updater, "download", lambda _r, progress: progress(50) or tmp_path)
    monkeypatch.setattr(updater, "start_installation", started.append)
    card = UpdateCard()
    card.quit_requested.connect(lambda: quits.append(1))
    card._work()
    assert "nejnovější" in card._text.text() and not started
    monkeypatch.setattr(updater, "check", lambda: release)
    card._work()
    assert "9.0.0" in card._text.text() and card._button.text() == "Nainstalovat a restartovat" and not started
    card._button.click()
    app.processEvents()
    assert started == [tmp_path] and quits == [1]
