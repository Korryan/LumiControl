"""Global shortcuts through RegisterHotKey.

Windows delivers only the registered combinations; no keyboard hook is
installed and no other input is visible to the application.
"""
from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes

WM_HOTKEY = 0x0312
_MODIFIERS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "meta": 0x8}
_NOREPEAT = 0x4000
_NAMED = {"space": 0x20, "pgup": 0x21, "pgdown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26,
          "right": 0x27, "down": 0x28, "ins": 0x2D, "del": 0x2E}


def parse_shortcut(text: str) -> tuple[int, int]:
    """Translate ``Ctrl+Alt+L`` to (modifiers, virtual key)."""
    parts = [p.strip().lower() for p in text.split("+")]
    *modifiers, key = parts
    if not modifiers or not all(m in _MODIFIERS for m in modifiers) or set(modifiers) == {"shift"}:
        raise ValueError("Zkratka musí obsahovat Ctrl, Alt nebo Win.")
    flags = 0
    for modifier in modifiers:
        flags |= _MODIFIERS[modifier]
    if len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    elif key in _NAMED:
        code = _NAMED[key]
    elif key[:1] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        code = 0x6F + int(key[1:])
    else:
        raise ValueError("Tuto klávesu nelze použít.")
    return flags, code


class HotkeyManager:
    def __init__(self, hwnd: int, on_action: Callable[[str], None]) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._hwnd = hwnd
        self._on_action = on_action
        self._ids: dict[int, str] = {}

    def apply(self, shortcuts: dict[str, str]) -> list[str]:
        """Register all shortcuts; returns the ones that are not available."""
        self.clear()
        failed = []
        for number, (action, text) in enumerate(shortcuts.items(), start=1):
            if not text:
                continue
            try:
                modifiers, key = parse_shortcut(text)
            except ValueError:
                failed.append(text)
                continue
            if self._user32.RegisterHotKey(self._hwnd, number, modifiers | _NOREPEAT, key):
                self._ids[number] = action
            else:
                failed.append(text)
        return failed

    def handle(self, identifier: int) -> None:
        if identifier in self._ids:
            self._on_action(self._ids[identifier])

    def clear(self) -> None:
        for number in self._ids:
            self._user32.UnregisterHotKey(self._hwnd, number)
        self._ids.clear()
