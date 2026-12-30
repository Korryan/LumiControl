"""Finds out whether Windows really shows our tray icon.

Qt ignores a refused Shell_NotifyIcon(NIM_ADD), which happens when a program
starts before the taskbar is ready, and then believes the icon exists. The
window title and icon id below come from qwindowssystemtrayicon.cpp.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

_NIM_MODIFY = 1
_WINDOW = "QTrayIconMessageWindow"
_ICON_ID = 0


class _IconData(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


_user32 = ctypes.WinDLL("user32")
_shell32 = ctypes.WinDLL("shell32")
_user32.FindWindowExW.restype = wintypes.HWND
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_IconData)]
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def _own_window() -> int | None:
    window, owner = None, wintypes.DWORD()
    while window := _user32.FindWindowExW(None, window, None, _WINDOW):
        _user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == os.getpid():
            return window
    return None


def notify(message: int) -> bool | None:
    """Send a message about our icon; None if Qt has not created its window."""
    window = _own_window()
    if window is None:
        return None
    data = _IconData(cbSize=ctypes.sizeof(_IconData), hWnd=window, uID=_ICON_ID)
    return bool(_shell32.Shell_NotifyIconW(message, ctypes.byref(data)))


def icon_registered() -> bool:
    """An empty change succeeds only for an icon known to the taskbar, even if the user keeps it hidden."""
    return notify(_NIM_MODIFY) is True
