"""Business logic: the desired lighting state and how it reaches devices.

Runs entirely on the core event loop; see :class:`core.runtime.Core` for the
thread-safe facade used by the UI.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from ..devices.base_device import Adapter, DeviceError
from .color import RGB, rgb_to_hsv, toned, uncalibrated, untoned
from .effects import Effect
from .lighting_state import (Connection, Group, GroupState, GroupStatus, Reading, Snapshot, Target, Tuning)
from .profile_manager import Profile, ProfileManager
from .settings_manager import SettingsManager
from .storage import load_or_none, write_json
from .synchronization import AdapterRuntime

log = logging.getLogger(__name__)
EXTERNAL_GRACE = 3.0      # ignore readings right after our own command
SAVE_DELAY = 1.0
SCHEDULE_TICK = 20.0
_PRIORITY = [Connection.CONNECTED, Connection.AUTH_FAILED, Connection.ERROR, Connection.CONNECTING,
             Connection.DISCONNECTED, Connection.DISABLED]


def uptime_seconds() -> float:
    """Seconds since Windows booted (0 when unavailable)."""
    if sys.platform != "win32":
        return 0.0
    kernel32 = ctypes.windll.kernel32
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    return kernel32.GetTickCount64() / 1000


class LightingManager:
    def __init__(self, folder: Path, settings: SettingsManager, profiles: ProfileManager,
                 adapters: list[Adapter], *, mock: bool = False, process_start: float | None = None) -> None:
        self.settings_manager = settings
        self.profiles = profiles
        self.mock = mock
        self.listeners: list[Callable[[Snapshot], None]] = []
        self.timeline: dict[Group, tuple[float, float]] = {}   # group -> (since start, since boot)
        self._process_start = process_start if process_start is not None else time.monotonic()
        self._state_path = folder / "state.json"
        self._load_state()
        self._started: set[Group] = set()
        self._adopt: set[Group] = set()
        self._blackouts: set[str] = set()
        self._tasks: list[asyncio.Task] = []
        self._save_handle: asyncio.TimerHandle | None = None
        self._notify_scheduled = False
        self.runtimes = [AdapterRuntime(a, on_status=lambda _r: self._changed(save=False),
                                        on_connected=self._on_connected, on_reading=self._on_reading,
                                        on_applied=self._on_applied) for a in adapters]

    @property
    def settings(self):
        return self.settings_manager.settings

    # -- persistence ----------------------------------------------------------
    def _load_state(self) -> None:
        raw = load_or_none(self._state_path)
        self._has_state = isinstance(raw, dict)
        raw = raw if isinstance(raw, dict) else {}
        base = GroupState.from_dict(raw.get("global"))
        self.color, self.brightness, self.effect = base.color, base.brightness, base.effect
        groups = raw.get("groups") if isinstance(raw.get("groups"), dict) else {}
        self.groups = {g: GroupState.from_dict(groups.get(g.value)) for g in Group}
        profile = raw.get("last_profile")
        self.last_profile: str | None = profile if isinstance(profile, str) else None
        self.active_profile = self.last_profile if raw.get("profile_active") is True else None

    def save_state(self) -> None:
        """Persist the *intended* state; a temporary blackout is never saved."""
        if self._save_handle:
            self._save_handle.cancel()
            self._save_handle = None
        write_json(self._state_path, {
            "global": {"color": self.color.hex, "brightness": self.brightness,
                       "effect": self.effect.to_dict() if self.effect else None},
            "groups": {g.value: s.to_dict() for g, s in self.groups.items()},
            "last_profile": self.last_profile,
            "profile_active": self.active_profile is not None,
        })

    def _save_quietly(self) -> None:
        try:
            self.save_state()
        except OSError as error:
            log.warning("Cannot save lighting state (%s)", type(error).__name__)

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> None:
        self._tasks = [asyncio.create_task(r.run(), name=r.adapter.name) for r in self.runtimes]
        self._tasks.append(asyncio.create_task(self._schedule_loop(), name="schedule"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._save_quietly()

    # -- user actions -----------------------------------------------------------
    def set_global_color(self, color: RGB) -> None:
        self.color = color
        if self.effect and self.effect.own_colors:
            self.effect = None
        self._edit(self._linked(), color=color)

    def set_global_effect(self, effect: Effect | None) -> None:
        self.effect = effect
        self._edit(self._linked(), effect=effect)

    def _linked(self) -> list[Group]:
        return [g for g, s in self.groups.items() if s.linked]

    def set_global_brightness(self, brightness: int) -> None:
        """Changes brightness only; colours of linked groups are preserved."""
        self.brightness = brightness
        self._edit(self._linked(), brightness=brightness)

    def set_group(self, group: Group, **changes: object) -> None:
        self._edit([group], **changes)

    def set_linked(self, group: Group, linked: bool) -> None:
        """Linking adopts the global values; unlinking keeps the current ones."""
        if linked:
            self._edit([group], linked=True, color=self.color, brightness=self.brightness,
                       effect=self.effect)
        else:
            self.groups[group].linked = False
            self._changed()

    def set_all_power(self, power: bool) -> None:
        self._edit(list(Group), power=power)

    def toggle_all(self) -> None:
        self.set_all_power(not self.snapshot().any_on)

    def step_brightness(self, delta: int) -> None:
        self.set_global_brightness(min(100, max(1, self.brightness + delta)))

    def activate_profile(self, profile_id: str) -> None:
        profile = self.profiles.get(profile_id)
        if profile is None:
            return
        self._user_action()
        for group in profile.groups:
            self._load_group(profile, group)
        if profile.overrides is not None:
            self.settings.openrgb_overrides = dict(profile.overrides)
            self._save_settings()
        self._sync_global()
        self.active_profile = self.last_profile = profile.id
        self._send(list(profile.groups), smooth=True)
        self._changed()

    def next_profile(self) -> None:
        items = self.profiles.profiles
        if items:
            index = next((i for i, p in enumerate(items) if p.id == self.last_profile), -1)
            self.activate_profile(items[(index + 1) % len(items)].id)

    def capture_groups(self) -> dict[Group, GroupState]:
        return {g: replace(s) for g, s in self.groups.items()}

    def save_to_profile(self, profile_id: str) -> None:
        """Replace what a profile contains by the current lighting of everything."""
        profile = self.profiles.get(profile_id)
        if profile is None:
            return
        groups = self.capture_groups()
        lit = next((s for s in groups.values() if s.power), None)
        self.profiles.upsert(replace(profile, groups=groups, overrides=dict(self.settings.openrgb_overrides),
                                     accent=lit.color if lit and not lit.effect else profile.accent))
        self.active_profile = self.last_profile = profile_id
        self._changed()

    def overrides_changed(self, group: Group) -> None:
        self.active_profile = None
        self._send([group])
        self._changed()

    def _save_settings(self) -> None:
        try:
            self.settings_manager.save()
        except OSError as error:
            log.warning("Cannot save settings (%s)", type(error).__name__)

    def reconnect(self) -> None:
        for runtime in self.runtimes:
            runtime.reconnect()

    def reconnect_adapter(self, name: str) -> None:
        for runtime in self.runtimes:
            if runtime.adapter.name == name:
                runtime.reconnect()

    def resend(self, groups: list[Group] | None = None) -> None:
        """Send the current state again, e.g. after tuning changed."""
        self._send(groups or list(Group))
        self._changed(save=False)

    async def save_to_hardware(self, device_key: str) -> None:
        """Explicit user action only; never called while adjusting sliders."""
        for runtime in self.runtimes:
            for device in runtime.devices:
                if device.key == device_key:
                    if not device.caps.hardware_save:
                        raise DeviceError("Zařízení nehlásí podporu uložení do paměti.")
                    await runtime.save_to_hardware(device_key, replace(self.target(device.group), effect=None))
                    self._send([device.group])
                    return
        raise DeviceError("Zařízení není připojeno.")

    # -- blackout (sleep, lock, shutdown) -----------------------------------------
    def start_blackout(self, reason: str) -> None:
        self._blackouts.add(reason)
        self._send(self._blackout_groups())
        self._changed()

    async def blackout_and_flush(self, reason: str, timeout: float = 2.5) -> None:
        self.start_blackout(reason)
        self._save_quietly()
        flushes = [asyncio.create_task(r.flush()) for r in self.runtimes]
        _done, late = await asyncio.wait(flushes, timeout=timeout)
        for task in late:
            task.cancel()

    def end_blackout(self, reason: str, restore: bool) -> None:
        if reason not in self._blackouts:
            return
        self._blackouts.discard(reason)
        groups = self._blackout_groups()
        if not restore:
            for group in groups:
                self.groups[group].power = False
        if not self._blackouts:
            self._send(groups)
        self._changed()

    def after_wake(self) -> None:
        """Devices may lose their state while the PC sleeps."""
        restore = self.settings.restore_after_wake
        if "sleep" in self._blackouts:
            self.end_blackout("sleep", restore)
        elif restore:
            self._send([g for g in Group if g is not Group.TAPO])
        self.reconnect()

    def _blackout_groups(self) -> list[Group]:
        return [Group(g) for g in self.settings.blackout_groups]

    # -- state to devices -----------------------------------------------------------
    def target(self, group: Group) -> Target:
        state = self.groups[group]
        dark = bool(self._blackouts) and group in self._blackout_groups()
        tuning = self._tuning(group)
        return Target(state.power and not dark, *tuning.apply(state.color, state.brightness),
                      base=(state.color, state.brightness), tuning=tuning, effect=state.effect)

    def _tuning(self, group: Group) -> Tuning:
        return self.settings.tuning_of(group.value) or Tuning()

    def _send(self, groups: list[Group], smooth: bool = False) -> None:
        targets = {g: self.target(g) for g in groups}
        for runtime in self.runtimes:
            runtime.submit(targets, self.settings.transition_ms if smooth else 0)

    def _edit(self, groups: list[Group], **changes: object) -> None:
        self._user_action()
        self.active_profile = None
        for group in groups:
            state = self.groups[group]
            if "color" in changes and "effect" not in changes:
                state = state.with_color(changes["color"])  # type: ignore[arg-type]
            self.groups[group] = replace(state, **changes)
        self._send(groups)
        self._changed()

    def _user_action(self) -> None:
        self._has_state = True
        self._adopt.clear()
        if self._blackouts:
            groups = self._blackout_groups()
            self._blackouts.clear()
            self._send(groups)

    def _load_group(self, profile: Profile, group: Group) -> None:
        """A group that a profile switches off keeps its look for when it is switched on again."""
        state = profile.groups.get(group)
        if state is not None:
            self.groups[group] = replace(state) if state.power else replace(self.groups[group], power=False)

    def _sync_global(self) -> None:
        """Make the global controls show what linked groups look like."""
        for state in self.groups.values():
            if state.linked and state.power:
                self.color, self.brightness, self.effect = state.color, state.brightness, state.effect
                return

    # -- runtime callbacks -----------------------------------------------------------
    def _on_connected(self, runtime: AdapterRuntime) -> None:
        present = {d.group for d in runtime.devices}
        for group in present:
            if group not in self._started:
                self._started.add(group)
                self._apply_startup(runtime, group)
            elif runtime.adapter.reapply_on_reconnect:
                runtime.submit({group: self.target(group)})
        self._changed(save=False)

    def _apply_startup(self, runtime: AdapterRuntime, group: Group) -> None:
        if runtime.is_waiting(group):
            return  # the user was faster than the device
        policy = self.settings.startup_policy[group.value]
        profile = self.profiles.get(self.settings.startup_profile.get(group.value)) if policy == "profile" else None
        if policy == "off":
            self.groups[group].power = False
        elif profile is not None:
            self._load_group(profile, group)
            self._load_overrides(profile, runtime, group)
            self._sync_global()
        elif policy != "last" or not self._has_state:
            self._adopt.add(group)      # keep: only read, never write
            return
        runtime.submit({group: self.target(group)})

    def _load_overrides(self, profile: Profile, runtime: AdapterRuntime, group: Group) -> None:
        """Startup is decided per group, so take only the colours of its own devices."""
        if profile.overrides is None:
            return
        keys = tuple(d.key for d in runtime.devices if d.group is group)
        ours = lambda k: any(k == key or k.startswith(key + "/") for key in keys)     # noqa: E731
        self.settings.openrgb_overrides = {
            **{k: v for k, v in self.settings.openrgb_overrides.items() if not ours(k)},
            **{k: v for k, v in profile.overrides.items() if ours(k)}}

    def _on_applied(self, _runtime: AdapterRuntime, groups: set[Group]) -> None:
        for group in groups - self.timeline.keys():
            self.timeline[group] = (time.monotonic() - self._process_start, uptime_seconds())
            log.info("First lighting applied: %s %.2f s after start, %.1f s after boot",
                     group.value, *self.timeline[group])

    def _on_reading(self, runtime: AdapterRuntime, readings: dict[Group, Reading]) -> None:
        """Adopt changes made elsewhere (mobile app) instead of fighting them."""
        if self._blackouts or runtime.has_pending:
            return
        if time.monotonic() - runtime.last_command < EXTERNAL_GRACE:
            return
        changed = False
        for group, reading in readings.items():
            if runtime.adapter.reapply_on_reconnect and group not in self._adopt:
                continue
            state = self.groups[group]
            if state.effect:
                if group not in self._adopt:
                    if reading.power != self.target(group).lit:     # switched in the mobile app
                        state.power = reading.power
                        if reading.power:
                            runtime.submit({group: self.target(group)})
                        else:
                            runtime.forget(group)
                        changed = True
                    continue
                state.effect, changed = None, True      # the device was left alone at startup
            self._adopt.discard(group)
            if self._differs(reading, self.target(group)):
                tuning = self._tuning(group)
                state.power = reading.power
                if reading.power and reading.color is not None and not (
                        tuning.tone and self._same_color(reading.color, self.target(group).color)):
                    state.color = untoned(reading.color, tuning.tone)
                if reading.power and reading.brightness:
                    value = rgb_to_hsv(toned(state.color, tuning.tone))[2] if tuning.tone else 100
                    state.brightness = uncalibrated(reading.brightness, tuning.level * value / 100)
                changed = True
        if changed:
            self.active_profile = None
            self._changed()

    @staticmethod
    def _differs(reading: Reading, target: Target) -> bool:
        if reading.power != target.lit:
            return True
        if not reading.power:
            return False
        value = rgb_to_hsv(target.color)[2]
        if reading.brightness is not None and abs(reading.brightness - target.brightness * value / 100) > 1.5:
            return True
        return reading.color is not None and not LightingManager._same_color(reading.color, target.color)

    @staticmethod
    def _same_color(first: RGB, second: RGB) -> bool:
        """Compare hue and saturation with a tolerance for device rounding."""
        (hue, sat, _), (r_hue, r_sat, _) = rgb_to_hsv(first), rgb_to_hsv(second)
        hue_gap = abs((r_hue - hue + 180) % 360 - 180)
        return abs(r_sat - sat) <= 3 and (min(sat, r_sat) <= 5 or hue_gap <= 4)

    # -- schedule ------------------------------------------------------------------
    async def _schedule_loop(self) -> None:
        last = datetime.now()
        while True:
            await asyncio.sleep(SCHEDULE_TICK)
            now = datetime.now()
            if self.settings.schedule_enabled:
                profile = due_profile(self.settings.schedule, last, now)
                if profile:
                    self.activate_profile(profile)
            last = now

    # -- notifications ----------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        return Snapshot(self.color, self.brightness, {g: replace(s) for g, s in self.groups.items()},
                        {g: self._status(g) for g in Group}, self.active_profile, bool(self._blackouts), self.mock,
                        self.effect)

    def _status(self, group: Group) -> GroupStatus:
        candidates = []
        for runtime in self.runtimes:
            if group not in runtime.adapter.groups:
                continue
            devices = [d for d in runtime.devices if d.group is group]
            if runtime.connection is Connection.CONNECTED and not devices:
                candidates.append(GroupStatus(Connection.DISABLED, "Nenalezeno žádné softwarově ovladatelné zařízení."))
            else:
                candidates.append(GroupStatus(runtime.connection, runtime.message, devices))
        candidates.sort(key=lambda s: _PRIORITY.index(s.connection))
        return candidates[0] if candidates else GroupStatus()

    def _changed(self, save: bool = True) -> None:
        loop = asyncio.get_running_loop()
        if save:
            if self._save_handle:
                self._save_handle.cancel()
            self._save_handle = loop.call_later(SAVE_DELAY, self._save_quietly)
        if not self._notify_scheduled:
            self._notify_scheduled = True
            loop.call_soon(self._notify)

    def _notify(self) -> None:
        self._notify_scheduled = False
        snapshot = self.snapshot()
        for listener in self.listeners:
            listener(snapshot)


def due_profile(rules: list[dict[str, str]], last: datetime, now: datetime) -> str | None:
    """Return the profile whose time was crossed most recently in (last, now]."""
    best: tuple[datetime, str] | None = None
    for rule in rules:
        hour, minute = map(int, rule["time"].split(":"))
        moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if moment > now:
            moment -= timedelta(days=1)
        if last < moment <= now and (best is None or moment > best[0]):
            best = (moment, rule["profile"])
    return best[1] if best else None

