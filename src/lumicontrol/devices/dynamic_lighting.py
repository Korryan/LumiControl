"""Windows Dynamic Lighting (HID LampArray) adapter.

Windows grants *background* control only to applications with package
identity (MSIX). This build is a plain executable, so Windows lets it control
a LampArray only while a LumiControl window is in the foreground. The adapter
reports that honestly as partial support and is disabled by default.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from ..core.lighting_state import Capabilities, DeviceInfo, Group, Reading, Support, Target
from ..core.settings_manager import Settings
from .base_device import Adapter, DeviceError, NotConfigured

log = logging.getLogger(__name__)
NOTE = ("Windows Dynamic Lighting: aplikace bez balíčku MSIX smí svítit jen tehdy, když je její okno aktivní. "
        "Trvalou barvu nastavte ve Windows: Nastavení → Přizpůsobení → Dynamické osvětlení.")


async def enumerate_lamp_arrays() -> list[tuple[str, str, Any]]:
    """Return (id, name, LampArray) for every connected HID LampArray."""
    from winrt.windows.devices.enumeration import DeviceInformation
    from winrt.windows.devices.lights import LampArray

    result = []
    selector = LampArray.get_device_selector()
    for info in await DeviceInformation.find_all_async_aqs_filter(selector):
        array = await LampArray.from_id_async(info.id)
        if array is not None:
            result.append((info.id, info.name, array))
    return result


def _group(kind: int) -> Group:
    # LampArrayKind: 1 = keyboard, 2 = mouse
    return {1: Group.KEYBOARD, 2: Group.MOUSE}.get(kind, Group.PC)


class DynamicLightingAdapter(Adapter):
    name = "Dynamic Lighting"
    min_interval = 0.05
    poll_interval = 15.0
    retry_initial = 5.0

    def __init__(self, settings: Callable[[], Settings], enumerate_arrays=enumerate_lamp_arrays) -> None:
        self._settings = settings
        self._enumerate = enumerate_arrays
        self._arrays: list[tuple[Group, Any]] = []

    @property
    def groups(self) -> tuple[Group, ...]:
        return (Group.KEYBOARD, Group.MOUSE, Group.PC)

    async def connect(self) -> list[DeviceInfo]:
        if not self._settings().dynamic_lighting_enabled:
            raise NotConfigured("Windows Dynamic Lighting je vypnuté.")
        try:
            found = await self._enumerate()
        except (OSError, ImportError) as error:
            raise DeviceError("Windows Dynamic Lighting není dostupné.") from error
        if not found:
            raise NotConfigured("Žádné zařízení nepodporuje Windows Dynamic Lighting.")
        self._arrays = [(_group(int(array.lamp_array_kind)), array) for _id, _name, array in found]
        return [DeviceInfo(f"lamp:{array.hardware_vendor_id:04X}:{array.hardware_product_id:04X}", name, group, "",
                           "USB HID LampArray", "Windows Dynamic Lighting",
                           f"{array.hardware_vendor_id:04X}:{array.hardware_product_id:04X}",
                           caps=Capabilities(native_brightness=True), support=Support.PARTIAL, note=NOTE)
                for (group, array), (_id, name, _a) in zip(self._arrays, found)]

    async def apply(self, targets: Mapping[Group, Target]) -> None:
        try:
            for group, array in self._arrays:
                if group in targets and array.is_available:
                    target = targets[group]
                    array.brightness_level = target.brightness / 100 if target.lit else 0.0
                    array.set_color((255, *target.color))
        except OSError as error:
            raise DeviceError("Zařízení Dynamic Lighting neodpovídá.") from error

    async def read(self) -> dict[Group, Reading]:
        if self._arrays and not all(array.is_connected for _group_, array in self._arrays):
            raise DeviceError("Zařízení Dynamic Lighting bylo odpojeno.")
        return {}

    async def close(self) -> None:
        self._arrays = []
