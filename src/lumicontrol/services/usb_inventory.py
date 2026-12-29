"""Read-only list of connected USB keyboards and mice (VID/PID, names).

Uses SetupAPI to read device properties. No HID device is ever opened, so
input is neither observed nor influenced.
"""
from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from dataclasses import dataclass

_IDS = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.I)
_CLASSES = {"Keyboard": "keyboard", "Mouse": "mouse"}


@dataclass(frozen=True)
class UsbInput:
    kind: str           # "keyboard" or "mouse"
    vid_pid: str
    name: str
    manufacturer: str


class _GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


class _DevInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("guid", _GUID), ("inst", wintypes.DWORD), ("reserved", ctypes.c_void_p)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]


# DEVPKEY_Device_BusReportedDeviceDesc: the product string sent by the device
_BUS_DESC = _PropertyKey(_GUID(0x540B947E, 0x8B40, 0x45BC, (ctypes.c_ubyte * 8)(
    0xA8, 0xA2, 0x6A, 0x0B, 0x89, 0x4C, 0xBD, 0xA2)), 4)
_SPDRP_DEVICEDESC, _SPDRP_CLASS, _SPDRP_MFG = 0x00, 0x07, 0x0B
_DIGCF_PRESENT, _DIGCF_ALLCLASSES = 0x02, 0x04


def list_usb_inputs() -> list[UsbInput]:
    if sys.platform != "win32":
        return []
    api = ctypes.WinDLL("setupapi", use_last_error=True)
    api.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    api.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    api.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DevInfo)]
    api.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DevInfo), wintypes.LPWSTR,
                                                wintypes.DWORD, ctypes.c_void_p]
    api.SetupDiGetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DevInfo), wintypes.DWORD,
                                                      ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    api.SetupDiGetDevicePropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DevInfo), ctypes.POINTER(_PropertyKey),
                                              ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.c_void_p, wintypes.DWORD]
    api.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    handle = api.SetupDiGetClassDevsW(None, None, None, _DIGCF_PRESENT | _DIGCF_ALLCLASSES)
    if handle in (None, ctypes.c_void_p(-1).value):
        return []
    found: dict[tuple[str, str], UsbInput] = {}
    product_names: dict[str, str] = {}
    try:
        index = 0
        info = _DevInfo(size=ctypes.sizeof(_DevInfo))
        buffer = ctypes.create_unicode_buffer(512)

        def registry(prop: int) -> str:
            ok = api.SetupDiGetDeviceRegistryPropertyW(handle, ctypes.byref(info), prop, None, buffer,
                                                       ctypes.sizeof(buffer) - 2, None)
            return buffer.value if ok else ""

        while api.SetupDiEnumDeviceInfo(handle, index, ctypes.byref(info)):
            index += 1
            if not api.SetupDiGetDeviceInstanceIdW(handle, ctypes.byref(info), buffer, 512, None):
                continue
            ids = _IDS.search(buffer.value)
            if not ids:
                continue
            vid_pid = f"{ids[1]}:{ids[2]}".upper()
            kind_type = wintypes.ULONG()
            if api.SetupDiGetDevicePropertyW(handle, ctypes.byref(info), ctypes.byref(_BUS_DESC),
                                             ctypes.byref(kind_type), buffer, ctypes.sizeof(buffer) - 2, None, 0):
                product_names.setdefault(vid_pid, buffer.value.strip())
            kind = _CLASSES.get(registry(_SPDRP_CLASS))
            if kind:
                found.setdefault((kind, vid_pid), UsbInput(
                    kind, vid_pid, registry(_SPDRP_DEVICEDESC), registry(_SPDRP_MFG)))
    finally:
        api.SetupDiDestroyDeviceInfoList(handle)
    return [UsbInput(i.kind, i.vid_pid, product_names.get(i.vid_pid) or i.name, i.manufacturer) for i in found.values()]
