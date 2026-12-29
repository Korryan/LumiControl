"""Single instance guard based on session-local kernel objects (no network)."""
from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

_ERROR_ALREADY_EXISTS = 183
_INFINITE = 0xFFFFFFFF


class SingleInstance:
    def __init__(self, name: str = "LumiControl") -> None:
        self._api = ctypes.WinDLL("kernel32", use_last_error=True)
        self._api.CreateMutexW.restype = self._api.CreateEventW.restype = wintypes.HANDLE
        self._api.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self._api.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self._api.SetEvent.argtypes = self._api.CloseHandle.argtypes = [wintypes.HANDLE]
        self._api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._mutex = self._api.CreateMutexW(None, False, f"Local\\{name}.Instance")
        self.is_first = ctypes.get_last_error() != _ERROR_ALREADY_EXISTS
        self._event = self._api.CreateEventW(None, False, False, f"Local\\{name}.Show")

    def signal_first(self) -> None:
        """Ask the running instance to show its panel."""
        self._api.SetEvent(self._event)

    def listen(self, callback: Callable[[], None]) -> None:
        def wait() -> None:
            while self._api.WaitForSingleObject(self._event, _INFINITE) == 0:
                callback()
        threading.Thread(target=wait, name="instance-listener", daemon=True).start()

    def close(self) -> None:
        self._api.CloseHandle(self._mutex)
