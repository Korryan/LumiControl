"""PC, keyboard and mouse lighting through the OpenRGB SDK server.

Notes verified against openrgb-python 0.3.8 and OpenRGB 1.1 sources:

* Protocol 3 is requested on purpose. It covers brightness and saving modes,
  while protocol 4 makes the library request a plugin list that OpenRGB 1.x
  does not answer in ``--server`` mode, which would delay startup by 10 s.
* ``MODE_FLAG_MANUAL_SAVE`` (1 << 8) is not named by the library, but the raw
  flag value is preserved. It is the only accepted proof of save support.
* Zones are never resized; a zone with 0 LEDs is reported to the user.
* Only the "Direct" mode is meant for streaming. Others, e.g. "Custom" of many
  keyboards, are flagged MODE_FLAG_AUTOMATIC_SAVE (1 << 9) or write to the
  device without saying so: frames would blink and wear its memory. Such
  devices are written once, after the user stops adjusting, and effects use
  the programs built into the device.
* Whole-device updates are preferred: several controllers (Kingston Fury RAM)
  redraw everything for each zone, and OpenRGB merges whole-device updates
  that arrive faster than the device can show them.
* The reported mode brightness is often a constant in OpenRGB, not a value
  read from the device (e.g. SinowealthKeyboard90). A keyboard dimmed by its
  own keys still claims full brightness, so the first write always sends it.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import socket
import struct
import subprocess
import time
import warnings
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

from openrgb import OpenRGBClient
from openrgb.utils import DeviceType, ModeColors, ModeFlags, PacketType, RGBColor

from ..core.color import BLACK, RGB, hsv_to_rgb, parse_hex, rgb_to_hsv, scale
from ..core.effects import BREATHE, CYCLE, Effect, needs_spread, pick_programs
from ..core.lighting_state import Capabilities, DeviceInfo, Group, Reading, Support, Target, Tuning, ZoneInfo
from ..core.settings_manager import Settings
from .base_device import Adapter, DeviceError, NotConfigured

log = logging.getLogger(__name__)
PROTOCOL = 3
SYNC_EVERY = 5             # frames sent ahead of what OpenRGB has processed
FLAG_MANUAL_SAVE = 1 << 8
SETTLE_SECONDS = 0.3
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
    static = by_name.get("static")
    if static is not None and static.color_mode is ModeColors.RANDOM and room_for_colors(static):
        static.color_mode = ModeColors.MODE_SPECIFIC    # OpenRGB reports what the device was showing, e.g. a rainbow
    if preferred and preferred.lower() in by_name:
        return by_name[preferred.lower()]
    usable = (ModeColors.PER_LED, ModeColors.MODE_SPECIFIC)
    for name in PREFERRED_MODES:
        if name in by_name and by_name[name].color_mode in usable:
            return by_name[name]
    return next((m for m in device.modes if m.color_mode in usable), None)


def is_direct(mode: Any) -> bool:
    return mode.color_mode is ModeColors.PER_LED and mode.name.lower().startswith("direct")


def room_for_colors(mode: Any) -> int:
    """How many colours chosen by the user the mode can show."""
    return (mode.colors_max or 0) if ModeFlags.HAS_MODE_SPECIFIC_COLOR in mode.flags and mode.colors else 0


def built_in_modes(device: Any, effect: Effect) -> list[Any]:
    """The device's own programs for an effect, best first."""
    by_name = {m.name: m for m in device.modes if m.color_mode is not ModeColors.PER_LED}
    return [by_name[n] for n in pick_programs(effect, room_of_modes(device))]


def room_of_modes(device: Any) -> dict[str, int]:
    return {m.name: room_for_colors(m) for m in device.modes if m.color_mode is not ModeColors.PER_LED}


def per_led_mode_of(device: Any) -> Any | None:
    """Mode with a colour for each LED; None if the device has only one LED to show."""
    if len(device.leds) < 2:
        return None
    modes = [m for m in device.modes if m.color_mode is ModeColors.PER_LED]
    return min(modes, key=lambda m: not m.name.lower().startswith("custom"), default=None)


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
        self._sent: dict[str, list[RGB]] = {}       # last animation frame of each device or zone
        self._held: dict[str, Target] = {}          # changes for devices that store what they get
        self._programs: dict[str, tuple] = {}       # built-in effect running in a device
        self._written: set[str] = set()             # devices whose real mode and brightness are known
        self._settling: asyncio.Task | None = None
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
        direct = mode is None or is_direct(mode)
        if not direct:
            notes.append("Zařízení nemá režim Direct. Každou změnu si samo ukládá, proto se do něj neposílá plynulá "
                         "animace a efekty běží jeho vlastním programem. Režimy: "
                         + ", ".join(m.name for m in device.modes) + ".")
        support = Support.NONE if mode is None else Support.PARTIAL if empty and len(empty) == len(zones) else Support.FULL
        return DeviceInfo(
            key, device.name, group_of(device.type), device.metadata.vendor or "", connection, "OpenRGB SDK",
            f"{ids[1]}:{ids[2]}".upper() if ids else "", zones,
            Capabilities(color=mode is not None, brightness=mode is not None,
                         native_brightness=bool(mode and ModeFlags.HAS_BRIGHTNESS in mode.flags),
                         hardware_save=save_mode_of(device) is not None,
                         modes=tuple(m.name for m in device.modes),
                         mode_colors=tuple(room_for_colors(m) for m in device.modes),
                         per_led=per_led_mode_of(device) is not None, direct=direct),
            support, " ".join(notes))

    # -- output -------------------------------------------------------------------
    async def apply(self, targets: Mapping[Group, Target]) -> None:
        await self._call(self._apply, dict(targets))
        if self._held:
            self._cancel_settling()
            self._settling = asyncio.create_task(self._settle_later())

    def _cancel_settling(self) -> None:
        if self._settling is not None:
            self._settling.cancel()
            self._settling = None

    async def _settle_later(self) -> None:
        await asyncio.sleep(SETTLE_SECONDS)
        with contextlib.suppress(DeviceError):      # the health check reports lost connections
            await self._call(self._write_held)

    async def settle(self) -> None:
        self._cancel_settling()
        await self._call(self._write_held)

    def _write_held(self) -> None:
        held, self._held = self._held, {}
        settings = self._settings()
        for key, target in held.items():
            device = self._keys.get(key)
            if device is not None and key not in settings.openrgb_disabled:
                self._write_stored(key, device, target, settings)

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
        if not is_direct(mode):
            if not frame:
                self._held[key] = target
            return
        self._held.pop(key, None)
        if not frame:
            self._enter_mode(key, device, mode, 100)
        self._send_colors(key, device, target, settings, now, frame)

    def _write_stored(self, key: str, device: Any, target: Target, settings: Settings) -> None:
        """One final write to a device that may keep it in its own memory."""
        mode = color_mode_of(device, settings.openrgb_modes.get(key))
        if mode is None:
            return
        if mode.color_mode not in (ModeColors.PER_LED, ModeColors.MODE_SPECIFIC):
            self._programs.pop(key, None)
            if target.lit:                      # effect chosen by the user, e.g. Rainbow
                own = settings.tuning_of(key)
                level = own.apply(*target.base)[1] if own and target.base else target.brightness
                self._enter_mode(key, device, mode, level)
                return
            mode = color_mode_of(device)        # effects cannot be black, so use a colour mode
            if mode is None:
                return
        elif target.effect and target.lit:
            single = per_led_mode_of(device)
            if single is not None and needs_spread(target.effect, room_of_modes(device)):
                self._programs.pop(key, None)
                self._enter_mode(key, device, single, 100)
                self._send_colors(key, device, target, settings, None, False)
                return
            if self._run_program(key, device, target, settings):
                return
            target = self._still(target)
        self._programs.pop(key, None)
        if mode.color_mode is ModeColors.MODE_SPECIFIC:
            color = _pack(self._resolve(key, None, group_of(device.type), target, settings))
            if (device.active_mode != mode.id or mode.colors != [color] * len(mode.colors or [1])
                    or key not in self._written):
                mode.colors = [color] * max(1, mode.colors_min or 1)
                self._enter_mode(key, device, mode, 100, force=True)
            return
        self._enter_mode(key, device, mode, 100)
        self._send_colors(key, device, target, settings, 0, False)

    @staticmethod
    def _still(target: Target) -> Target:
        """What a device shows when it has no program for the effect: its first colour."""
        effect = target.effect
        if effect is None or not effect.own_colors or not effect.colors:
            return replace(target, effect=None)
        brightness = target.base[1] if target.base else target.brightness
        color, level = target.tuning.apply(effect.colors[0], brightness)
        return replace(target, color=color, brightness=level, base=(effect.colors[0], brightness), effect=None)

    def _run_program(self, key: str, device: Any, target: Target, settings: Settings) -> bool:
        """Start an effect inside the device. It is sent once and then runs without the computer."""
        effect = target.effect
        assert effect is not None
        own, base, brightness, tuning = self._look(key, None, group_of(device.type), target, settings)
        if own is not None and effect.own_colors:
            return False
        colors = list(effect.colors) if effect.own_colors else [own or base]
        tuned = [tuning.apply(c, brightness) for c in colors]
        level = tuned[0][1] if tuned else tuning.apply(base, brightness)[1]
        for mode in built_in_modes(device, effect):
            try:
                self._start_program(key, device, mode, tuned, level, effect.pace)
                return True
            except (ValueError, TypeError, AssertionError):     # refused by the library before sending
                log.warning("Built-in mode %r has an unusable description", mode.name)
        return False

    def _start_program(self, key: str, device: Any, mode: Any, tuned: list[tuple[RGB, int]], level: int,
                       pace: float) -> None:
        native = ModeFlags.HAS_BRIGHTNESS in mode.flags and mode.brightness_max is not None
        room = room_for_colors(mode)
        if tuned and room:
            packed = [_pack(c if native else scale(c, lvl)) for c, lvl in tuned[:room]]
            mode.colors = packed + [packed[-1]] * ((mode.colors_min or 1) - len(packed))
            mode.color_mode = ModeColors.MODE_SPECIFIC
        elif ModeFlags.HAS_RANDOM_COLOR in mode.flags:
            mode.color_mode = ModeColors.RANDOM
        # Some descriptions contradict their flags, which the library refuses to send.
        if ModeFlags.HAS_MODE_SPECIFIC_COLOR not in mode.flags:
            mode.colors = mode.colors_min = mode.colors_max = None
        elif mode.colors is None:
            mode.colors, mode.colors_min, mode.colors_max = [], 0, 0
        if ModeFlags.HAS_SPEED in mode.flags and mode.speed_min is not None and mode.speed_max is not None:
            mode.speed = round(mode.speed_min + (mode.speed_max - mode.speed_min) * pace)
        program = (mode.id, mode.speed, level if native else None, mode.color_mode, tuple(mode.colors or ()))
        if device.active_mode != mode.id or self._programs.get(key) != program:     # a repeat would restart it
            self._enter_mode(key, device, mode, level, force=True)
            self._programs[key] = program

    def _send_colors(self, key: str, device: Any, target: Target, settings: Settings, now: float | None,
                     frame: bool) -> None:
        """Send all LEDs at once if every zone is ours, otherwise zone by zone."""
        group = group_of(device.type)
        zones = [z for z in device.zones if z.leds]
        ours = [z for z in zones if f"{key}/{z.id}" not in settings.openrgb_disabled]
        looks: list[tuple[Any, list[RGB]]] = []
        for zone in ours:
            zone_key = f"{key}/{zone.id}"
            if target.effect and target.lit:
                looks.append((zone, self._effect_colors(key, zone_key, zone, group, target, settings, now)))
            else:
                looks.append((zone, [self._resolve(key, zone_key, group, target, settings)] * len(zone.leds)))
        if ours and len(ours) == len(zones) and sum(len(z.leds) for z in zones) == len(device.leds):
            whole = [BLACK] * len(device.leds)
            for zone, colors in looks:
                for led, color in zip(zone.leds, colors):
                    whole[led.id] = color
            looks = [(device, whole)]
        for part, colors in looks:
            name = key if part is device else f"{key}/{part.id}"
            if not frame or colors != self._sent.get(name):
                self._sent[name] = colors
                part.set_colors([_pack(c) for c in colors], fast=True)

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
                       now: float | None) -> list[RGB]:
        """One animation frame, or a still picture without a time. A zone with its own colour does not take part in effects that change colours."""
        effect = target.effect
        assert effect is not None
        own, color, brightness, tuning = self._look(key, zone_key, group, target, settings)
        count = len(zone.leds)
        if own is not None and effect.own_colors:
            return [scale(*tuning.apply(own, brightness))] * count
        final = lambda c: scale(*tuning.apply(c, brightness))     # noqa: E731
        if now is None:
            places = positions(zone)
            last = max(places) or 1
            return [final(effect.spread_at(p / last)) for p in places]
        if effect.kind in (CYCLE, BREATHE):
            return [final(effect.color_at(now, None, own or color))] * count
        return [final(effect.color_at(now, p, own or color)) for p in positions(zone)]

    def _level_unknown(self, key: str, mode: Any) -> bool:
        return ModeFlags.HAS_BRIGHTNESS in mode.flags and key not in self._written

    def _enter_mode(self, key: str, device: Any, mode: Any, brightness: int, force: bool = False) -> None:
        """Switch mode only when needed: a redundant switch can cause a flash."""
        change = force or device.active_mode != mode.id or self._level_unknown(key, mode)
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
            self._written.add(key)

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
        if self._held and self._client is not None:     # e.g. quitting right after a change
            with contextlib.suppress(DeviceError):
                await self.settle()
        self._cancel_settling()
        self._disconnect()

    def _disconnect(self) -> None:
        client, self._client, self._keys = self._client, None, {}
        self._sent.clear()
        self._held = {}
        self._programs.clear()
        self._written.clear()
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
