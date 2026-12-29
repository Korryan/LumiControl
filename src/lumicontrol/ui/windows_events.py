"""Power, session, shutdown and hotkey messages from Windows."""
from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QWidget

from ..services.hotkey_manager import WM_HOTKEY

log = logging.getLogger(__name__)
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST, WM_WTSSESSION_CHANGE = 0x0218, 0x02B1
PBT_APMSUSPEND, PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC = 0x4, 0x7, 0x12
WTS_SESSION_LOCK, WTS_SESSION_UNLOCK = 0x7, 0x8


def classify(message: int, wparam: int) -> str | None:
    """Translate a window message to an event name."""
    if message == WM_POWERBROADCAST:
        return {PBT_APMSUSPEND: "sleep", PBT_APMRESUMEAUTOMATIC: "wake", PBT_APMRESUMESUSPEND: "wake"}.get(wparam)
    if message == WM_WTSSESSION_CHANGE:
        return {WTS_SESSION_LOCK: "lock", WTS_SESSION_UNLOCK: "unlock"}.get(wparam)
    if message == WM_ENDSESSION:
        return "shutdown" if wparam else "shutdown_cancelled"
    return None


class WindowsEvents(QAbstractNativeEventFilter):
    """Hidden top-level window that receives system broadcasts."""

    def __init__(self, on_event: Callable[[str], None], on_hotkey: Callable[[int], None]) -> None:
        super().__init__()
        self._on_event, self._on_hotkey = on_event, on_hotkey
        self._ending = False
        self._window = QWidget()
        self._window.setWindowTitle("LumiControl events")
        self.hwnd = int(self._window.winId())
        self._wts = ctypes.WinDLL("wtsapi32")
        self._wts.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
        if not self._wts.WTSRegisterSessionNotification(self.hwnd, 0):
            log.warning("Session notifications are not available")

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_ENDSESSION:
                # React to whichever window hears it first: Qt starts quitting right after.
                if not (self._ending and msg.wParam):
                    self._ending = bool(msg.wParam)
                    self._on_event(classify(msg.message, int(msg.wParam)))
            elif msg.hWnd == self.hwnd:
                if msg.message == WM_HOTKEY:
                    self._on_hotkey(int(msg.wParam))
                    return True, 0
                event = classify(msg.message, int(msg.wParam))
                if event:
                    self._on_event(event)
        return False, 0
