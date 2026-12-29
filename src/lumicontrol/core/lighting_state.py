"""Unified lighting state model shared by the core, the adapters and the UI."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum

from .color import BLACK, RGB, WHITE, calibrated, parse_hex, scale, toned


class Group(str, Enum):
    PC = "pc"
    KEYBOARD = "keyboard"
    MOUSE = "mouse"
    TAPO = "tapo"


GROUP_NAMES = {
    Group.PC: "Počítač",
    Group.KEYBOARD: "Klávesnice",
    Group.MOUSE: "Myš",
    Group.TAPO: "LED pásek",
}


class Connection(str, Enum):
    DISABLED = "disabled"          # integration switched off or not configured
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"  # temporary, retried automatically
    AUTH_FAILED = "auth_failed"    # needs the user, never retried automatically
    ERROR = "error"                # connected but unusable


class Support(str, Enum):
    FULL = "Plně podporováno"
    PARTIAL = "Částečně podporováno"
    MANUAL = "Pouze ruční nastavení"
    NONE = "Nepodporováno"
    UNKNOWN = "Neověřeno"


@dataclass(frozen=True)
class Capabilities:
    color: bool = True
    brightness: bool = True
    native_brightness: bool = False
    hardware_save: bool = False
    modes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ZoneInfo:
    key: str
    name: str
    led_count: int


@dataclass(frozen=True)
class DeviceInfo:
    """A physical device reported by an adapter."""

    key: str
    name: str
    group: Group
    vendor: str = ""
    connection: str = ""       # e.g. "USB", "SMBus", "Wi-Fi"
    integration: str = ""      # e.g. "OpenRGB SDK"
    vid_pid: str = ""
    zones: tuple[ZoneInfo, ...] = ()
    caps: Capabilities = Capabilities()
    support: Support = Support.FULL
    note: str = ""


@dataclass
class GroupState:
    """What the user wants a group to look like.

    ``color`` is always the unscaled base colour and is never changed by
    switching the light off or by a blackout.
    """

    power: bool = True
    color: RGB = WHITE
    brightness: int = 100
    linked: bool = True

    def to_dict(self) -> dict:
        return {"power": self.power, "color": self.color.hex,
                "brightness": self.brightness, "linked": self.linked}

    @classmethod
    def from_dict(cls, raw: object, default: "GroupState | None" = None) -> "GroupState":
        """Build a state from untrusted JSON; invalid fields use the default."""
        state = replace(default) if default else cls()
        if not isinstance(raw, dict):
            return state
        if isinstance(raw.get("power"), bool):
            state.power = raw["power"]
        if isinstance(raw.get("linked"), bool):
            state.linked = raw["linked"]
        if is_percent(raw.get("brightness")):
            state.brightness = raw["brightness"]
        try:
            state.color = parse_hex(raw.get("color", ""))
        except ValueError:
            pass
        return state


@dataclass(frozen=True)
class Tuning:
    """Permanent correction of one group, device or zone.

    It is applied on top of whatever colour and brightness is chosen, so
    devices can share a colour and still be matched to each other.
    """

    tone: int = 0        # -90 (towards black) .. 90 (towards white)
    level: int = 100     # percent of the chosen brightness

    def apply(self, color: RGB, brightness: int) -> tuple[RGB, int]:
        return toned(color, self.tone), calibrated(brightness, self.level)


@dataclass(frozen=True)
class Target:
    """Effective output for one group after calibration and blackout."""

    power: bool
    color: RGB
    brightness: int
    base: tuple[RGB, int] | None = None    # before group tuning, for devices tuned on their own

    @property
    def lit(self) -> bool:
        return self.power and self.brightness > 0 and self.color != BLACK

    @property
    def scaled(self) -> RGB:
        return scale(self.color, self.brightness) if self.lit else BLACK


@dataclass(frozen=True)
class Reading:
    """State read back from a device."""

    power: bool
    color: RGB | None
    brightness: int | None
    note: str = ""


@dataclass
class GroupStatus:
    connection: Connection = Connection.DISABLED
    message: str = ""
    devices: list[DeviceInfo] = field(default_factory=list)


@dataclass
class Snapshot:
    """Immutable-by-convention copy handed over to the UI thread."""

    color: RGB
    brightness: int
    groups: dict[Group, GroupState]
    status: dict[Group, GroupStatus]
    active_profile: str | None
    blackout: bool
    mock: bool

    @property
    def any_on(self) -> bool:
        return any(state.power for group, state in self.groups.items()
                   if self.status[group].connection is not Connection.DISABLED)


def is_percent(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100
