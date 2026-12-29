"""Combines detected devices into rows for the compatibility dashboard."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ..core.lighting_state import DeviceInfo, Support
from .usb_inventory import UsbInput


@dataclass(frozen=True)
class CompatRow:
    key: str
    name: str
    vendor: str
    connection: str
    vid_pid: str
    status: str
    color: str
    brightness: str
    storage: str
    persistence: str
    integration: str
    support: Support
    note: str
    tested: bool


MANUAL_NOTE = ("Zařízení je připojené, ale žádné podporované rozhraní neumí ovládat jeho podsvícení. "
               "Pokud svítí, nastavte ho klávesovými zkratkami nebo softwarem výrobce.")


def build_rows(devices: Iterable[DeviceInfo], usb: Iterable[UsbInput], tested: Iterable[str]) -> list[CompatRow]:
    """Software-controlled devices first, then other keyboards and mice.

    A device is never reported as supported just because of its name.
    """
    devices, tested = list(devices), set(tested)
    yes_no = {True: "Ano (zjištěno)", False: "Ne"}
    rows = [CompatRow(
        d.key, d.name, d.vendor or "Neuvedeno", d.connection, d.vid_pid or "–", "Připojeno",
        yes_no[d.caps.color],
        "Ano, v zařízení" if d.caps.native_brightness else "Ano, přepočtem barvy" if d.caps.brightness else "Ne",
        "Ano (hlásí OpenRGB)" if d.caps.hardware_save else "Neohlášeno",
        "Po uložení do paměti, ověřte studeným startem" if d.caps.hardware_save else "Neověřeno",
        d.integration, d.support, d.note, d.key in tested) for d in devices]
    controlled = {d.vid_pid for d in devices if d.vid_pid}
    for item in usb:
        if item.vid_pid in controlled:
            continue
        rows.append(CompatRow(
            f"usb:{item.kind}:{item.vid_pid}", item.name or ("Klávesnice" if item.kind == "keyboard" else "Myš"),
            item.manufacturer or "Neuvedeno", "USB HID", item.vid_pid, "Připojeno", "Neověřeno", "Neověřeno",
            "Neověřeno", "Neověřeno", "Žádná", Support.UNKNOWN, MANUAL_NOTE, False))
    return rows


def to_text(rows: Iterable[CompatRow]) -> str:
    """Plain text report; contains no serial numbers, addresses or accounts."""
    parts = []
    for r in rows:
        parts.append("\n".join((
            f"{r.name} ({r.vendor})", f"  Stav: {r.support.value}" + (", fyzicky vyzkoušeno" if r.tested else ""),
            f"  Připojení: {r.connection}, VID:PID {r.vid_pid}", f"  Integrace: {r.integration}",
            f"  Barva: {r.color} | Jas: {r.brightness}", f"  Uložení profilu: {r.storage} | Po startu: {r.persistence}",
            *([f"  Poznámka: {r.note}"] if r.note else []))))
    return "\n\n".join(parts) or "Žádné zařízení nebylo nalezeno."
