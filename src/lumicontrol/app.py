"""Application entry point.

Order matters: the lighting core starts first and the GUI libraries are
imported afterwards, so lights are set before any window code is loaded.
"""
from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

from .core.lighting_manager import LightingManager
from .core.lighting_state import Group
from .core.profile_manager import ProfileManager
from .core.runtime import Core
from .core.settings_manager import SettingsManager
from .core.storage import data_dir
from .devices.base_device import DeferredAdapter
from .services.credential_manager import CredentialManager
from .services.logging_setup import configure_logging
from .services.single_instance import SingleInstance

log = logging.getLogger(__name__)


def build_core(mock: bool, credentials: CredentialManager, started: float) -> Core:
    """Wire settings, profiles and adapters. Mock and real devices never mix."""
    folder = data_dir(mock)
    settings = SettingsManager(folder)
    configure_logging(folder, settings.settings.logging_enabled)

    def factory() -> LightingManager:
        if mock:
            from .devices.mock_device import create_mock_adapters
            adapters = list(create_mock_adapters())
        else:
            from .devices.dynamic_lighting import DynamicLightingAdapter
            from .devices.openrgb_controller import OpenRGBAdapter

            def current():
                return settings.settings

            def load_tapo():
                from .devices.tapo_controller import TapoAdapter
                return TapoAdapter(current, credentials.get, settings.save)

            def tapo_missing():
                ready = current().tapo_enabled and current().tapo_host
                return None if ready else "LED pásek zatím není nastavený."
            adapters = [OpenRGBAdapter(current), DynamicLightingAdapter(current),
                        DeferredAdapter("Tapo", (Group.TAPO,), load_tapo, tapo_missing, delay=0.5)]
        return LightingManager(folder, settings, ProfileManager(folder), adapters, mock=mock, process_start=started)
    return Core(factory)


def self_check() -> int:
    """Verify that every bundled integration loads. Touches no device."""
    import importlib

    results = []
    for name in ("lumicontrol.devices.openrgb_controller", "lumicontrol.devices.tapo_controller",
                 "winrt.windows.devices.lights", "winrt.windows.devices.enumeration", "lumicontrol.ui.application"):
        try:
            importlib.import_module(name)
            results.append((True, name))
        except Exception as error:
            results.append((False, f"{name}: {type(error).__name__}: {error}"))
    results.append((CredentialManager().secure_storage_available, "Windows Credential Manager"))
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "self-check.txt").write_text(
        "\n".join(f"{'OK  ' if ok else 'FAIL'} {text}" for ok, text in results), encoding="utf-8")
    return 0 if all(ok for ok, _ in results) else 1


def main(argv: list[str]) -> int:
    started = time.monotonic()
    parser = argparse.ArgumentParser("LumiControl")
    parser.add_argument("--startup", action="store_true", help="started automatically with Windows")
    parser.add_argument("--mock", action="store_true", help="use simulated devices only")
    parser.add_argument("--self-check", action="store_true", help="write self-check.txt to the data folder and exit")
    parser.add_argument("--apply-update", type=Path, metavar="FOLDER", help=argparse.SUPPRESS)
    parser.add_argument("--wait-for", type=int, default=0, metavar="PID", help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if options.apply_update:        # started by the old version from the download folder
        from .services.updater import apply_update
        return apply_update(options.apply_update, options.wait_for)
    if options.self_check:
        return self_check()

    instance = SingleInstance("LumiControl.Mock" if options.mock else "LumiControl")
    if not instance.is_first:
        instance.signal_first()
        return 0
    credentials = CredentialManager()
    core = build_core(options.mock, credentials, started)
    core.start()
    try:
        from .ui.application import run_ui
        minimized = options.startup and core.manager.settings.start_minimized
        return run_ui(core, credentials, instance, show_panel=not minimized, by_windows=options.startup)
    finally:
        core.stop()
        instance.close()
