"""Per-adapter runtime: connection supervision, coalescing and rate limiting."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

from ..devices.base_device import Adapter, AuthenticationFailed, DeviceError, NotConfigured
from .color import BLACK, RGB, mix
from .lighting_state import Connection, DeviceInfo, Group, Reading, Target

log = logging.getLogger(__name__)
CONNECT_TIMEOUT = 25.0
OPERATION_TIMEOUT = 12.0
STABLE_AFTER = 10.0          # a session this long resets the retry backoff
TRANSITION_STEP = 0.04


def _between(start: Target, end: Target, progress: float) -> Target:
    """One frame of a fade, including the base for individually tuned devices."""
    (color_a, level_a), (color_b, level_b) = _base(start), _base(end)
    color = color_b if not level_a else color_a if not level_b else mix(color_a, color_b, progress)
    return Target(True, mix(start.scaled, end.scaled, progress), 100,
                  base=(color, round(level_a + (level_b - level_a) * progress)))


def _base(target: Target) -> tuple[RGB, int]:
    if not target.lit:
        return BLACK, 0
    return target.base or (target.color, target.brightness)


class _Restart(Exception):
    """Internal: the user asked for a fresh connection."""


class AdapterRuntime:
    """Owns one adapter. A failure here never affects other runtimes.

    Commands are coalesced: only the newest target per group is kept, so
    dragging a slider cannot build up a queue, and the final value is
    always applied - even when the device was offline in the meantime.
    """

    def __init__(self, adapter: Adapter, *,
                 on_status: Callable[["AdapterRuntime"], None],
                 on_connected: Callable[["AdapterRuntime"], None],
                 on_reading: Callable[["AdapterRuntime", dict[Group, Reading]], None],
                 on_applied: Callable[["AdapterRuntime", set[Group]], None]) -> None:
        self.adapter = adapter
        self.connection = Connection.CONNECTING
        self.message = ""
        self.devices: list[DeviceInfo] = []
        self.last_command = 0.0
        self._on_status, self._on_connected = on_status, on_connected
        self._on_reading, self._on_applied = on_reading, on_applied
        self._pending: dict[Group, Target] = {}
        self._smooth_ms = 0
        self._last: dict[Group, Target] = {}
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._restart = False
        self._lock = asyncio.Lock()

    # -- commands (event loop thread) -------------------------------------
    def submit(self, targets: dict[Group, Target], smooth_ms: int = 0) -> None:
        wanted = {g: t for g, t in targets.items() if g in self.adapter.groups}
        if not wanted:
            return
        self._pending.update(wanted)
        self._smooth_ms = smooth_ms
        self.last_command = time.monotonic()
        self._idle.clear()
        self._wake.set()

    def forget(self, group: Group) -> None:
        """Stop animating a group that was switched off elsewhere."""
        self._last.pop(group, None)

    def _animated(self) -> dict[Group, Target]:
        if self.adapter.runs_effects:
            return {}
        return {g: t for g, t in self._last.items() if t.effect and t.lit}

    def _rendered(self, targets: dict[Group, Target]) -> dict[Group, Target]:
        now = time.monotonic()
        return targets if self.adapter.per_led or self.adapter.runs_effects else {g: t.frame(now) for g, t in targets.items()}

    def reconnect(self) -> None:
        self._restart = True
        self._wake.set()

    @property
    def has_pending(self) -> bool:
        return bool(self._pending) or not self._idle.is_set()

    def is_waiting(self, group: Group) -> bool:
        return group in self._pending

    async def flush(self) -> None:
        """Wait until everything submitted so far was sent (if connected)."""
        if self.connection is Connection.CONNECTED:
            await self._idle.wait()
            with contextlib.suppress(DeviceError):
                await self.adapter.settle()

    async def save_to_hardware(self, device_key: str, target: Target) -> None:
        if self.connection is not Connection.CONNECTED:
            raise DeviceError("Zařízení není připojeno.")
        async with self._lock:
            await asyncio.wait_for(self.adapter.save_to_hardware(device_key, target), CONNECT_TIMEOUT)

    # -- supervision --------------------------------------------------------
    async def run(self) -> None:
        delay = self.adapter.retry_initial
        try:
            while True:
                started = time.monotonic()
                connected = False
                try:
                    self._restart = False
                    if self.connection is not Connection.DISCONNECTED:
                        self._set_status(Connection.CONNECTING, "")
                    async with self._lock:
                        self.devices = await asyncio.wait_for(self.adapter.connect(), CONNECT_TIMEOUT)
                    connected = True
                    self._set_status(Connection.CONNECTED, "")
                    self._on_connected(self)
                    await self._session()
                except _Restart:
                    delay = self.adapter.retry_initial
                    await self._close()
                    continue
                except NotConfigured as error:
                    self._set_status(Connection.DISABLED, str(error))
                    wait = None
                except AuthenticationFailed as error:
                    # Never hammer the device with wrong credentials.
                    self._set_status(Connection.AUTH_FAILED, str(error))
                    wait = None
                except (DeviceError, OSError, TimeoutError) as error:
                    message = str(error) if isinstance(error, DeviceError) else "Zařízení neodpovídá."
                    log.info("%s: connection problem (%s)", self.adapter.name, type(error).__name__)
                    self._set_status(Connection.DISCONNECTED, message)
                    wait = delay
                except Exception:
                    log.exception("%s: unexpected adapter failure", self.adapter.name)
                    self._set_status(Connection.DISCONNECTED, "Neočekávaná chyba zařízení, zkouším znovu.")
                    wait = delay
                await self._close()
                if connected and time.monotonic() - started > STABLE_AFTER:
                    delay = self.adapter.retry_initial
                    wait = wait and delay
                await self._sleep(wait)
                delay = min(delay * 2, self.adapter.retry_max)
        finally:
            await self._close()

    async def _sleep(self, seconds: float | None) -> None:
        """Wait for the retry delay; only an explicit reconnect cuts it short."""
        deadline = None if seconds is None else time.monotonic() + seconds
        while not self._restart:
            self._wake.clear()
            timeout = None if deadline is None else deadline - time.monotonic()
            if timeout is not None and timeout <= 0:
                return
            try:
                await asyncio.wait_for(self._wake.wait(), timeout)
            except TimeoutError:
                return

    async def _session(self) -> None:
        next_poll = next_frame = time.monotonic()
        shown: dict[Group, Target] = {}
        while True:
            if self._restart:
                raise _Restart
            self._wake.clear()
            if self._pending:
                await self._apply_pending()
                shown = {}
                await asyncio.sleep(self.adapter.min_interval)
                continue
            self._idle.set()
            animated, now = self._animated(), time.monotonic()
            frame_due = bool(animated) and now >= next_frame
            # A light with its own remote control is asked first, so that an
            # animation never switches it back on.
            if now >= next_poll or frame_due and not self.adapter.reapply_on_reconnect:
                async with self._lock:
                    reading = await asyncio.wait_for(self.adapter.read(), OPERATION_TIMEOUT)
                if not self._pending:
                    self._on_reading(self, reading)
                next_poll = time.monotonic() + self.adapter.poll_interval
                if self._pending or not frame_due:
                    continue
                animated = self._animated()
            if frame_due:
                frame = self._rendered(animated)
                if self.adapter.per_led or frame != shown:
                    async with self._lock:
                        await asyncio.wait_for(self.adapter.animate(frame), OPERATION_TIMEOUT)
                    shown = frame
                steps = [t.effect.frame_interval for t in animated.values() if t.effect]
                next_frame = time.monotonic() + max(self.adapter.frame_interval, min(steps, default=0))
                continue
            timeout = (min(next_poll, next_frame) if animated else next_poll) - now
            try:
                await asyncio.wait_for(self._wake.wait(), timeout)
            except TimeoutError:
                pass

    async def _apply_pending(self) -> None:
        targets, self._pending = self._pending, {}
        smooth, self._smooth_ms = self._smooth_ms, 0
        try:
            if smooth and self.adapter.supports_transitions:
                await self._transition(targets, smooth)
                if self._pending.keys() >= targets.keys():
                    return  # superseded while fading
            async with self._lock:
                await asyncio.wait_for(self.adapter.apply(self._rendered(targets)), OPERATION_TIMEOUT)
        except BaseException:
            for group, target in targets.items():   # keep for the next connection
                self._pending.setdefault(group, target)
            raise
        self._last.update(targets)
        self._on_applied(self, set(targets))

    async def _transition(self, targets: dict[Group, Target], duration_ms: int) -> None:
        moving = {g: (self._last[g], t) for g, t in targets.items()
                  if g in self._last and self._last[g].scaled != t.scaled and not (t.effect or self._last[g].effect)}
        if not moving:
            return
        start, duration = time.monotonic(), duration_ms / 1000
        while not self._pending and (progress := (time.monotonic() - start) / duration) < 1:
            frame = {g: _between(a, b, progress) for g, (a, b) in moving.items()}
            async with self._lock:
                await asyncio.wait_for(self.adapter.apply(frame), OPERATION_TIMEOUT)
            await asyncio.sleep(TRANSITION_STEP)

    async def _close(self) -> None:
        try:
            await asyncio.wait_for(self.adapter.close(), 3)
        except Exception as error:
            log.debug("%s: close failed (%s)", self.adapter.name, type(error).__name__)

    def _set_status(self, connection: Connection, message: str) -> None:
        if connection is not Connection.CONNECTED:
            self.devices = []
        if (connection, message) != (self.connection, self.message) or connection is Connection.CONNECTED:
            self.connection, self.message = connection, message
            self._on_status(self)
