"""Interface implemented by every integration."""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping

from ..core.lighting_state import DeviceInfo, Group, Reading, Target


class DeviceError(Exception):
    """Temporary failure; the message is Czech and safe to show and log."""


class AuthenticationFailed(DeviceError):
    """Credentials were refused; retrying needs a user decision."""


class NotConfigured(DeviceError):
    """The integration has nothing to connect to yet."""


class Adapter(ABC):
    """One integration method. All methods run on the core event loop.

    Implementations must never block the loop and must raise
    :class:`DeviceError` subclasses for every expected failure.
    """

    name: str = ""
    min_interval: float = 0.05        # rate limit between two commands
    poll_interval: float = 5.0
    retry_initial: float = 1.0
    retry_max: float = 60.0
    supports_transitions: bool = False
    reapply_on_reconnect: bool = True  # False: adopt the device state instead
    frame_interval: float = 0.07       # fastest useful animation step
    runs_effects: bool = False         # True: the device animates by itself, effects are sent once
    per_led: bool = False              # True: gets the effect itself instead of single colours

    @property
    @abstractmethod
    def groups(self) -> tuple[Group, ...]:
        """Groups this adapter may serve."""

    @abstractmethod
    async def connect(self) -> list[DeviceInfo]: ...

    @abstractmethod
    async def apply(self, targets: Mapping[Group, Target]) -> None: ...

    async def animate(self, targets: Mapping[Group, Target]) -> None:
        """Show the next frame of running effects."""
        await self.apply(targets)

    async def settle(self) -> None:
        """Write changes that were held back until the user stops adjusting."""

    @abstractmethod
    async def read(self) -> dict[Group, Reading]:
        """Return the current state; also serves as a health check."""

    @abstractmethod
    async def close(self) -> None: ...

    async def save_to_hardware(self, device_key: str, target: Target) -> None:
        raise DeviceError("Toto zařízení nepodporuje uložení do paměti.")


class DeferredAdapter(Adapter):
    """Loads a slow integration in the background on first connection.

    python-kasa needs seconds to import. Loading it lazily means PC lighting
    never waits for the strip, and nothing is loaded when it is not used.
    """

    def __init__(self, name: str, groups: tuple[Group, ...], load: Callable[[], Adapter],
                 unavailable: Callable[[], str | None], delay: float = 0.0) -> None:
        self.name = name
        self._groups, self._load, self._unavailable = groups, load, unavailable
        self._delay = delay
        self._inner: Adapter | None = None
        self.reapply_on_reconnect = False
        self.retry_initial, self.retry_max = 2.0, 120.0

    @property
    def groups(self) -> tuple[Group, ...]:
        return self._groups

    @property
    def min_interval(self) -> float:  # type: ignore[override]
        return self._inner.min_interval if self._inner else 0.1

    @property
    def poll_interval(self) -> float:  # type: ignore[override]
        return self._inner.poll_interval if self._inner else 20.0

    @property
    def frame_interval(self) -> float:  # type: ignore[override]
        return self._inner.frame_interval if self._inner else 1.0

    @property
    def runs_effects(self) -> bool:  # type: ignore[override]
        return self._inner.runs_effects if self._inner else False

    async def connect(self) -> list[DeviceInfo]:
        reason = self._unavailable()
        if reason:
            raise NotConfigured(reason)
        if self._inner is None:
            await asyncio.sleep(self._delay)    # let PC lighting go first
            self._inner = await asyncio.get_running_loop().run_in_executor(None, self._load)
        return await self._inner.connect()

    async def apply(self, targets: Mapping[Group, Target]) -> None:
        assert self._inner is not None
        await self._inner.apply(targets)

    async def read(self) -> dict[Group, Reading]:
        assert self._inner is not None
        return await self._inner.read()

    async def close(self) -> None:
        if self._inner is not None:
            await self._inner.close()
