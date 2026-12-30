"""Validated application settings. Credentials never belong here."""
from __future__ import annotations

import ipaddress
import re
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .color import parse_hex
from .lighting_state import Group, Tuning, is_percent
from .storage import load_or_none, write_json

STARTUP_POLICIES = ("keep", "last", "profile", "off")
THEMES = ("dark", "light", "system")
HOTKEY_ACTIONS = ("toggle", "panel", "brighter", "dimmer", "next_profile")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def valid_host(host: str) -> bool:
    """Accept private/loopback/link-local IPs or a plain host name."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return bool(_HOST.match(host)) and not re.fullmatch(r"[\d.]+", host)
    return address.version == 4 and (address.is_private or address.is_link_local) and not address.is_unspecified


def _default_policies() -> dict[str, str]:
    # The strip is also controlled from a phone, so it is left alone.
    return {"pc": "last", "keyboard": "last", "mouse": "last", "tapo": "keep"}


@dataclass
class Settings:
    theme: str = "dark"
    # OpenRGB
    openrgb_enabled: bool = True
    openrgb_host: str = "127.0.0.1"
    openrgb_port: int = 6742
    openrgb_path: str = ""
    openrgb_autostart: bool = False
    openrgb_disabled: list[str] = field(default_factory=list)       # device/zone keys left untouched
    openrgb_modes: dict[str, str] = field(default_factory=dict)     # device key -> mode name
    openrgb_overrides: dict[str, str] = field(default_factory=dict)  # device/zone key -> HEX colour
    # Tapo
    tapo_enabled: bool = False
    tapo_host: str = ""
    tapo_connection: dict[str, Any] = field(default_factory=dict)   # non-secret protocol parameters
    tapo_poll_seconds: int = 20
    # Windows Dynamic Lighting
    dynamic_lighting_enabled: bool = False
    # Lighting
    tuning: dict[str, dict[str, int]] = field(default_factory=dict)  # group/device/zone key -> {"tone", "level"}
    transition_ms: int = 0
    favorites: list[str] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)
    # Startup and shutdown
    autostart: bool = False
    start_minimized: bool = True
    last_autostart: str = ""         # when Windows last started the application, for the settings page
    startup_policy: dict[str, str] = field(default_factory=_default_policies)
    startup_profile: dict[str, str] = field(default_factory=dict)
    restore_after_wake: bool = False
    off_on_sleep: bool = False
    off_on_shutdown: bool = False
    off_on_lock: bool = False
    restore_on_unlock: bool = False
    blackout_groups: list[str] = field(default_factory=lambda: [g.value for g in Group])
    # Extras
    schedule_enabled: bool = False
    schedule: list[dict[str, str]] = field(default_factory=list)    # {"time": "HH:MM", "profile": id}
    hotkeys: dict[str, str] = field(default_factory=dict)           # action -> "Ctrl+Alt+L"
    logging_enabled: bool = False
    tested_devices: list[str] = field(default_factory=list)         # keys the user confirmed physically

    @classmethod
    def from_dict(cls, raw: object) -> "Settings":
        """Build settings from untrusted JSON, dropping everything invalid."""
        result = cls()
        if not isinstance(raw, dict):
            return result
        groups = {g.value for g in Group}
        for item in fields(cls):
            if item.name not in raw:
                continue
            value, default = raw[item.name], getattr(result, item.name)
            if type(value) is not type(default):
                continue
            if isinstance(value, list):
                value = value[:500]
            if _valid(item.name, value):
                setattr(result, item.name, value)
        if "tuning" not in raw and isinstance(raw.get("calibration"), dict):     # settings from 1.0
            result.tuning = {g: {"level": v} for g, v in raw["calibration"].items() if g in groups}
        result.tuning = {k: _tuning(v) for k, v in result.tuning.items() if isinstance(k, str) and isinstance(v, dict)}
        policies = _default_policies()
        policies.update({k: v for k, v in result.startup_policy.items() if k in groups and v in STARTUP_POLICIES})
        result.startup_policy = policies
        result.startup_profile = {k: v for k, v in _strings(result.startup_profile).items() if k in groups}
        result.openrgb_modes = _strings(result.openrgb_modes)
        result.openrgb_overrides = {k: v for k, v in _strings(result.openrgb_overrides).items() if _is_hex(v)}
        for name in ("openrgb_disabled", "tested_devices"):
            setattr(result, name, [v for v in getattr(result, name) if isinstance(v, str)])
        result.favorites = [v for v in result.favorites if _is_hex(v)][:18]
        result.recent = [v for v in result.recent if _is_hex(v)][:9]
        result.blackout_groups = [v for v in result.blackout_groups if v in groups]
        result.hotkeys = {k: v for k, v in _strings(result.hotkeys).items() if k in HOTKEY_ACTIONS}
        result.schedule = sorted(
            ({"time": r["time"], "profile": r["profile"]} for r in result.schedule
             if isinstance(r, dict) and isinstance(r.get("time"), str) and _TIME.match(r["time"])
             and isinstance(r.get("profile"), str)), key=lambda r: r["time"])
        allowed = ("device_family", "encryption_type", "login_version", "https", "http_port")
        result.tapo_connection = {k: v for k, v in result.tapo_connection.items()
                                  if k in allowed and isinstance(v, (str, int, bool))}
        return result

    def tuning_of(self, *keys: str | None) -> Tuning | None:
        """The first tuning found, so pass the most specific key first."""
        for key in keys:
            if key and key in self.tuning:
                return Tuning(**self.tuning[key])
        return None

    def set_tuning(self, key: str, value: Tuning | None) -> None:
        """Replace the whole dictionary, because the core thread may be reading it."""
        others = {k: v for k, v in self.tuning.items() if k != key}
        self.tuning = others if value is None else {**others, key: asdict(value)}


def _valid(name: str, value: Any) -> bool:
    if name == "theme":
        return value in THEMES
    if name == "openrgb_host":
        return valid_host(value)
    if name == "tapo_host":
        return value == "" or valid_host(value)
    if name == "openrgb_port":
        return 1 <= value <= 65535
    if name == "tapo_poll_seconds":
        return 5 <= value <= 600
    if name == "transition_ms":
        return 0 <= value <= 3000
    return True


def _is_hex(value: object) -> bool:
    try:
        parse_hex(value)  # type: ignore[arg-type]
        return True
    except ValueError:
        return False


def _tuning(raw: dict) -> dict[str, int]:
    tone, level = raw.get("tone"), raw.get("level")
    good_tone = isinstance(tone, int) and not isinstance(tone, bool) and -90 <= tone <= 90
    return {"tone": tone if good_tone else 0, "level": level if is_percent(level) and level >= 1 else 100}


def _strings(raw: dict) -> dict[str, str]:
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}


class SettingsManager:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "settings.json"
        self._lock = threading.Lock()   # saved from both the UI and the core thread
        self.settings = Settings.from_dict(load_or_none(self.path))

    def save(self) -> None:
        with self._lock:
            write_json(self.path, asdict(self.settings))
