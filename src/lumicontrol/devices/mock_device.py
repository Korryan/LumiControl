"""Simulated devices for UI development. Only used with ``--mock``."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping

from ..core.color import RGB, WHITE, hsv_to_rgb, rgb_to_hsv
from ..core.lighting_state import Capabilities, DeviceInfo, Group, Reading, Target, ZoneInfo
from .base_device import Adapter, DeviceError


class MockAdapter(Adapter):
    """Keeps state in memory; ``failing`` simulates an unplugged device."""

    def __init__(self, name: str, devices: list[DeviceInfo], *, latency: float = 0.01,
                 adopts_state: bool = False) -> None:
        self.name = name
        self.devices = devices
        self.latency = latency
        self.failing = False
        self.reapply_on_reconnect = not adopts_state
        self.supports_transitions = not adopts_state
        self.retry_initial, self.retry_max, self.poll_interval = 0.5, 3.0, 2.0
        self.state: dict[Group, Reading] = {g: Reading(True, WHITE, 100) for g in self.groups}
        self.applied: list[dict[Group, Target]] = []
        self.saved: list[tuple[str, Target]] = []

    @property
    def groups(self) -> tuple[Group, ...]:
        return tuple(dict.fromkeys(d.group for d in self.devices))

    async def _io(self) -> None:
        await asyncio.sleep(self.latency)
        if self.failing:
            raise DeviceError("Simulovaný výpadek zařízení.")

    async def connect(self) -> list[DeviceInfo]:
        await self._io()
        return self.devices

    async def apply(self, targets: Mapping[Group, Target]) -> None:
        await self._io()
        self.applied.append(dict(targets))
        for group, target in targets.items():
            if target.lit:
                color, brightness = target.color, target.brightness
                if not self.reapply_on_reconnect:   # like the real strip: full-value colour, separate brightness
                    hue, saturation, value = rgb_to_hsv(color)
                    color, brightness = hsv_to_rgb(hue, saturation), max(1, round(brightness * value / 100))
                self.state[group] = Reading(True, color, brightness)
            else:
                self.state[group] = Reading(False, None, None)

    async def read(self) -> dict[Group, Reading]:
        await self._io()
        return dict(self.state)

    async def save_to_hardware(self, device_key: str, target: Target) -> None:
        await self._io()
        self.saved.append((device_key, target))

    async def close(self) -> None:
        return None

    def external_change(self, group: Group, color: RGB, brightness: int, power: bool = True) -> None:
        """Pretend somebody used the vendor's mobile application."""
        self.state[group] = Reading(power, color, brightness)


def create_mock_adapters() -> list[MockAdapter]:
    def zones(key: str, *items: tuple[str, int]) -> tuple[ZoneInfo, ...]:
        return tuple(ZoneInfo(f"{key}/{i}", name, count) for i, (name, count) in enumerate(items))

    pc = [
        DeviceInfo("mock-board", "Simulovaná základní deska", Group.PC, "Mock", "USB", "Simulace", "",
                   zones("mock-board", ("Aura Mainboard", 4), ("Aura Addressable 1", 60), ("Aura Addressable 2", 0)),
                   Capabilities(hardware_save=True, modes=("Direct", "Static", "Rainbow"))),
        DeviceInfo("mock-ram", "Simulovaná paměť RAM", Group.PC, "Mock", "SMBus", "Simulace", "",
                   zones("mock-ram", ("DRAM", 10)), Capabilities(native_brightness=True, modes=("Direct", "Static"))),
    ]
    keyboard = [DeviceInfo("mock-kb", "Simulovaná klávesnice", Group.KEYBOARD, "Mock", "USB", "Simulace")]
    mouse = [DeviceInfo("mock-mouse", "Simulovaná myš", Group.MOUSE, "Mock", "USB", "Simulace")]
    tapo = [DeviceInfo("mock-tapo", "Simulovaný LED pásek", Group.TAPO, "Mock", "Wi-Fi", "Simulace",
                       caps=Capabilities(native_brightness=True))]
    return [MockAdapter("Počítač", pc), MockAdapter("Klávesnice", keyboard), MockAdapter("Myš", mouse),
            MockAdapter("LED pásek", tapo, latency=0.08, adopts_state=True)]
