"""PC, keyboard and mouse lighting through the OpenRGB SDK server.

Notes verified against openrgb-python 0.3.8 and OpenRGB 1.1 sources:

* Protocol 3 is requested on purpose. It covers brightness and saving modes,
  while protocol 4 makes the library request a plugin list that OpenRGB 1.x
  does not answer in ``--server`` mode, which would delay startup by 10 s.
* ``MODE_FLAG_MANUAL_SAVE`` (1 << 8) is not named by the library, but the raw
  flag value is preserved. It is the only accepted proof of save support.
* Zones are never resized; a zone with 0 LEDs is reported to the user.
"""
from __future__ import annotations

import asyncio
import logging
import re
import socket
import struct
import subprocess
import time
import warnings
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from openrgb import OpenRGBClient
from openrgb.utils import DeviceType, ModeColors, ModeFlags, PacketType, RGBColor

from ..core.color import BLACK, RGB, hsv_to_rgb, parse_hex, rgb_to_hsv, scale
from ..core.effects import BREATHE, CYCLE
from ..core.lighting_state import Capabilities, DeviceInfo, Group, Reading, Support, Target, Tuning, ZoneInfo
from ..core.settings_manager import Settings
from .base_device import Adapter, DeviceError, NotConfigured

log = logging.getLogger(__name__)
PROTOCOL = 3
SYNC_EVERY = 5             # frames sent ahead of what OpenRGB has processed
FLAG_MANUAL_SAVE = 1 << 8
PREFERRED_MODES = ("direct", "custom", "static")
OFFLINE = ("OpenRGB SDK Server neběží. Spusťte OpenRGB, otevřete záložku „SDK Server“ "
           "a klikněte na „Start Server“.")
_VID_PID = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)


def group_of(device_type: DeviceType) -> Group:
    if device_type in (DeviceType.KEYBOARD, DeviceType.KEYPAD):
        return Group.KEYBOARD
    if device_type is DeviceType.MOUSE:
        return Group.MOUSE
    return Group.PC


def color_mode_of(device: Any, preferred: str | None = None) -> Any | None:
    """Pick the mode used for plain colours."""
    by_name = {m.name.lower(): m for m in device.modes}
    if preferred and preferred.lower() in by_name:
        return by_name[preferred.lower()]
    usable = (ModeColors.PER_LED, ModeColors.MODE_SPECIFIC)
    for name in PREFERRED_MODES:
        if name in by_name and by_name[name].color_mode in usable:
            return by_name[name]
    return next((m for m in device.modes if m.color_mode in usable), None)


def positions(zone: Any) -> list[float]:
    """Place of each LED from left to right (0..1); keyboards describe their layout as a matrix."""
    count = len(zone.leds)
    result = [i / max(1, count) for i in range(count)]
    for line in getattr(zone, "matrix_map", None) or []:
        for column, led in enumerate(line):
            if led is not None and led < count:
                result[led] = column / len(line)
    return result


def save_mode_of(device: Any) -> Any | None:
    """Return the Static mode if OpenRGB declares it can be stored on the device."""
    return next((m for m in device.modes
                 if m.name.lower() == "static" and int(m.flags) & FLAG_MANUAL_SAVE), None)


class OpenRGBAdapter(Adapter):
    name = "OpenRGB"
    min_interval = 0.04
    poll_interval = 3.0
    retry_initial = 0.5
    retry_max = 10.0           # local port, cheap to check; keeps startup fast
    supports_transitions = True
    per_led = True

    def __init__(self, settings: Callable[[], Settings], client_factory: Callable[..., Any] = OpenRGBClient) -> None:
        self._settings = settings
        self._factory = client_factory
        self._client: Any = None
        self._keys: dict[str, Any] = {}
        self._executor = ThreadPoolExecutor(1, "openrgb")
        self._launched = False
        self._sent: dict[str, list[RGB]] = {}       # last animation frame of each zone
        self._frames = 0

    @property
    def groups(self) -> tuple[Group, ...]:
        return (Group.PC, Group.KEYBOARD, Group.MOUSE)

    async def _call(self, function: Callable[..., Any], *args: Any) -> Any:
        """Run blocking library code on the dedicated thread."""
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor, function, *args)
        except (DeviceError, asyncio.CancelledError):
            raise
        except (OSError, ConnectionError) as error:
            raise DeviceError(OFFLINE if self._client is None else "Spojení s OpenRGB bylo přerušeno.") from error
        except Exception as error:
            log.warning("OpenRGB call failed: %s", type(error).__name__)
            raise DeviceError("OpenRGB vrátilo neočekávanou odpověď.") from error

    # -- connection -------------------------------------------------------------
    async def connect(self) -> list[DeviceInfo]:
        settings = self._settings()
        if not settings.openrgb_enabled:
            raise NotConfigured("Ovládání přes OpenRGB je vypnuté.")
        try:
            return await self._call(self._connect, settings.openrgb_host, settings.openrgb_port)
        except DeviceError:
            if settings.openrgb_autostart and not self._launched and settings.openrgb_host in ("127.0.0.1", "localhost"):
                self._launched = True   # at most once per run
                await self._call(launch_openrgb, settings.openrgb_path, settings.openrgb_port)
            raise

    def _connect(self, host: str, port: int) -> list[DeviceInfo]:
        self._disconnect()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            client = self._factory(host, port, "LumiControl", PROTOCOL)
        sock = getattr(client.comms, "sock", None)
        if sock is not None:
            sock.settimeout(4.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)     # frames are many small packets
        self._client = client
        self._keys = {}
        seen: dict[str, int] = {}
        for device in client.devices:
            if device is None:
                raise DeviceError("OpenRGB právě vyhledává zařízení.")
            base = f"{device.name}|{device.metadata.serial or ''}"
            seen[base] = seen.get(base, 0) + 1
            self._keys[f"{base}|{seen[base]}"] = device
        return [self._describe(key, device) for key, device in self._keys.items()]

    def _describe(self, key: str, device: Any) -> DeviceInfo:
        location = device.metadata.location or ""
        ids = _VID_PID.search(location)
        connection = "USB" if location.upper().startswith("HID") else "SMBus / I2C" if "I2C" in location.upper() else location[:30]
        zones = tuple(ZoneInfo(f"{key}/{z.id}", z.name, len(z.leds)) for z in device.zones)
        mode = color_mode_of(device)
        notes = []
        empty = [z.name for z in zones if z.led_count == 0]
        if empty:
            notes.append("Zóny bez nastaveného počtu LED (nastavte v OpenRGB tlačítkem „Resize“): " + ", ".join(empty))
        if mode is None:
            notes.append("Zařízení nenabízí režim s volitelnou barvou.")
        support = Support.NONE if mode is None else Support.PARTIAL if empty and len(empty) == len(zones) else Support.FULL
        return DeviceInfo(
            key, device.name, group_of(device.type), device.metadata.vendor or "", connection, "OpenRGB SDK",
            f"{ids[1]}:{ids[2]}".upper() if ids else "", zones,
            Capabilities(color=mode is not None, brightness=mode is not None,
                         native_brightness=bool(mode and ModeFlags.HAS_BRIGHTNESS in mode.flags),
                         hardware_save=save_mode_of(device) is not None,
                         modes=tuple(m.name for m in device.modes)),
            support, " ".join(notes))

    # -- output -------------------------------------------------------------------
    async def apply(self, targets: Mapping[Group, Target]) -> None:
        await self._call(self._apply, dict(targets))

    async def animate(self, targets: Mapping[Group, Target]) -> None:
        await self._call(self._apply, dict(targets), True)

    def _apply(self, targets: dict[Group, Target], frame: bool = False) -> None:
        if self._client is None:
            raise DeviceError("OpenRGB není připojeno.")
        settings, now = self._settings(), time.monotonic()
        if not frame:
            self._sent.clear()
        for key, device in self._keys.items():
            target = targets.get(group_of(device.type))
            if target is None or key in settings.openrgb_disabled:
                continue
            self._apply_device(key, device, target, settings, now, frame)
        self._frames = self._frames + 1 if frame else 0
        if self._frames >= SYNC_EVERY:
            self._frames = 0
            self._wait_until_processed()

    def _wait_until_processed(self) -> None:
        """Ask a cheap question; the answer comes after everything sent before.

        Without this, a slow device would build up a queue and react to the
        user seconds late.
        """
        comms = self._client.comms
        comms.send_header(0, PacketType.REQUEST_CONTROLLER_COUNT, 0)     # keeps the library's lock
        try:
            data = b""
            while len(data) < 20:
                part = comms.sock.recv(20 - len(data))
                if not part:
                    raise ConnectionError
                data += part
        finally:
            comms.lock.release()
        if struct.unpack("4sIII", data[:16])[2] != PacketType.REQUEST_CONTROLLER_COUNT:
            raise DeviceError("Seznam zařízení v OpenRGB se změnil.")

    def _apply_device(self, key: str, device: Any, target: Target, settings: Settings, now: float, frame: bool) -> None:
        mode = color_mode_of(device, settings.openrgb_modes.get(key))
        if mode is None:
            return
        if frame and mode.color_mode is not ModeColors.PER_LED:
            return      # setting a mode may be stored permanently by the device, so never do it in a loop
        if mode.color_mode not in (ModeColors.PER_LED, ModeColors.MODE_SPECIFIC):
            if target.lit:                      # effect chosen by the user, e.g. Rainbow
                own = settings.tuning_of(key)
                level = own.apply(*target.base)[1] if own and target.base else target.brightness
                self._enter_mode(device, mode, level)
                return
            mode = color_mode_of(device)        # effects cannot be black, so use a colour mode
            if mode is None:
                return
        if mode.color_mode is ModeColors.MODE_SPECIFIC:
            color = _pack(self._resolve(key, None, group_of(device.type), target, settings))
            if device.active_mode != mode.id or mode.colors != [color] * len(mode.colors or [1]):
                mode.colors = [color] * max(1, mode.colors_min or 1)
                self._enter_mode(device, mode, 100, force=True)
            return
        if not frame:
            self._enter_mode(device, mode, 100)
        for zone in device.zones:
            zone_key = f"{key}/{zone.id}"
            if zone_key in settings.openrgb_disabled or not zone.leds:
                continue
            group = group_of(device.type)
            if not target.effect or not target.lit:
                zone.set_color(_pack(self._resolve(key, zone_key, group, target, settings)), fast=True)
                continue
            colors = self._effect_colors(key, zone_key, zone, group, target, settings, now)
            if not frame or colors != self._sent.get(zone_key):
                self._sent[zone_key] = colors
                zone.set_colors([_pack(c) for c in colors], fast=True)

    @staticmethod
    def _look(key: str, zone_key: str | None, group: Group, target: Target,
              settings: Settings) -> tuple[RGB | None, RGB, int, Tuning]:
        """Own colour if any, base colour, brightness and tuning; the zone wins over the device and the group."""
        override = settings.openrgb_overrides.get(zone_key or "") or settings.openrgb_overrides.get(key)
        color, brightness = target.base or (target.color, target.brightness)
        tuning = (settings.tuning_of(zone_key, key) or (settings.tuning_of(group.value) if target.base else None)
                  or Tuning())
        return parse_hex(override) if override else None, color, brightness, tuning

    def _resolve(self, key: str, zone_key: str | None, group: Group, target: Target, settings: Settings) -> RGB:
        """Final static colour for a zone."""
        if not target.power or not target.brightness:
            return BLACK
        own, color, brightness, tuning = self._look(key, zone_key, group, target, settings)
        if own is None and settings.tuning_of(zone_key, key) is None:
            return target.scaled
        return scale(*tuning.apply(own or color, brightness))

    def _effect_colors(self, key: str, zone_key: str, zone: Any, group: Group, target: Target, settings: Settings,
                       now: float) -> list[RGB]:
        """One animation frame. A zone with its own colour does not take part in effects that change colours."""
        effect = target.effect
        assert effect is not None
        own, color, brightness, tuning = self._look(key, zone_key, group, target, settings)
        count = len(zone.leds)
        if own is not None and effect.own_colors:
            return [scale(*tuning.apply(own, brightness))] * count
        final = lambda c: scale(*tuning.apply(c, brightness))     # noqa: E731
        if effect.kind in (CYCLE, BREATHE):
            return [final(effect.color_at(now, None, own or color))] * count
        return [final(effect.color_at(now, p, own or color)) for p in positions(zone)]

    @staticmethod
    def _enter_mode(device: Any, mode: Any, brightness: int, force: bool = False) -> None:
        """Switch mode only when needed: a redundant switch can cause a flash."""
        change = force or device.active_mode != mode.id
        if ModeFlags.HAS_BRIGHTNESS in mode.flags and mode.brightness_max is not None:
            low, high = mode.brightness_min or 0, mode.brightness_max
            wanted = round(low + (high - low) * brightness / 100)
            if mode.brightness != wanted:
                mode.brightness = wanted
                change = True
        if change:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                device.set_mode(mode)

    async def save_to_hardware(self, device_key: str, target: Target) -> None:
        await self._call(self._save, device_key, target)

    def _save(self, device_key: str, target: Target) -> None:
        device = self._keys.get(device_key)
        if device is None:
            raise DeviceError("Zařízení není připojeno.")
        mode = save_mode_of(device)
        if mode is None:
            raise DeviceError("OpenRGB u tohoto zařízení nehlásí podporu uložení do paměti.")
        color = _pack(self._resolve(device_key, None, group_of(device.type), target, self._settings()))
        if mode.color_mode is ModeColors.MODE_SPECIFIC:
            mode.colors = [color] * max(1, mode.colors_min or 1)
            device.set_mode(mode, save=True)
        else:
            device.set_mode(mode)
            device.set_color(color, fast=True)
            device.save_mode()

    # -- input -----------------------------------------------------------------------
    async def read(self) -> dict[Group, Reading]:
        return await self._call(self._read)

    def _read(self) -> dict[Group, Reading]:
        self._check_alive()
        readings: dict[Group, Reading] = {}
        for device in self._keys.values():
            group = group_of(device.type)
            if group in readings or not device.colors:
                continue
            first = device.colors[0]
            hue, sat, value = rgb_to_hsv(RGB(first.red, first.green, first.blue))
            if value > 0:
                readings[group] = Reading(True, hsv_to_rgb(hue, sat), max(1, round(value)))
        return readings

    def _check_alive(self) -> None:
        """Detect a closed socket or a device list change without any traffic."""
        sock = getattr(self._client.comms, "sock", None) if self._client else None
        if sock is None:
            raise DeviceError("Spojení s OpenRGB bylo přerušeno.")
        timeout = sock.gettimeout()
        try:
            sock.setblocking(False)
            data = sock.recv(1, socket.MSG_PEEK)
        except BlockingIOError:
            return
        finally:
            sock.settimeout(timeout)
        # Empty: the server closed. Otherwise: an unsolicited "device list updated".
        raise DeviceError("Seznam zařízení v OpenRGB se změnil." if data else "OpenRGB bylo ukončeno.")

    async def close(self) -> None:
        self._disconnect()

    def _disconnect(self) -> None:
        client, self._client, self._keys = self._client, None, {}
        self._sent.clear()
        if client is not None:
            client.disconnect()


def _pack(color: RGB) -> RGBColor:
    return RGBColor(color.r, color.g, color.b)


def launch_openrgb(path: str, port: int) -> None:
    """Start the user's own OpenRGB installation, never a second instance."""
    executable = Path(path)
    if not path or executable.suffix.lower() != ".exe" or not executable.is_file():
        raise DeviceError("Cesta k OpenRGB.exe není platná. Opravte ji v nastavení.")
    flags = subprocess.CREATE_NO_WINDOW
    running = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpenRGB.exe", "/NH"],
                             capture_output=True, text=True, creationflags=flags, timeout=10, check=False)
    if "openrgb.exe" in running.stdout.lower():
        raise DeviceError("OpenRGB běží, ale nemá zapnutý SDK Server. " + OFFLINE.split(". ", 1)[1])
    subprocess.Popen([str(executable), "--server", "--server-port", str(port), "--startminimized"],
                     creationflags=flags | subprocess.DETACHED_PROCESS, close_fds=True)
    log.info("OpenRGB started at user's request")
    time.sleep(0.5)
