"""Bridge between Qt widgets and the core thread."""
from __future__ import annotations

from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any

from PySide6.QtCore import QObject, Signal

from ..core.lighting_state import Snapshot
from ..core.runtime import Core
from ..core.settings_manager import Settings
from ..services.credential_manager import CredentialManager


class Controller(QObject):
    """Widgets call this object; it never blocks the GUI thread."""

    snapshot_changed = Signal(object)
    profiles_changed = Signal()
    settings_changed = Signal()
    _finished = Signal(object, object, object)

    def __init__(self, core: Core, credentials: CredentialManager) -> None:
        super().__init__()
        self.core = core
        self.manager = core.manager
        self.credentials = credentials
        self.snapshot: Snapshot = self.manager.snapshot()
        self.snapshot_changed.connect(self._store)
        self._finished.connect(lambda callback, result, error: callback(result, error))
        # Emitted from the core thread, delivered through the Qt event queue.
        self.manager.listeners.append(self.snapshot_changed.emit)
        core.call(self.manager._changed, False)

    def _store(self, snapshot: Snapshot) -> None:
        self.snapshot = snapshot

    @property
    def settings(self) -> Settings:
        return self.manager.settings

    @property
    def profiles(self):
        return self.manager.profiles

    def save_settings(self) -> None:
        self.manager.settings_manager.save()
        self.settings_changed.emit()

    def do(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self.core.call(function, *args, **kwargs)

    def run_async(self, coroutine: Coroutine[Any, Any, Any], callback: Callable[[Any, Exception | None], None]) -> None:
        """Run a coroutine on the core; ``callback(result, error)`` runs in the GUI thread."""
        def done(future: Future) -> None:
            if future.cancelled():
                return
            error = future.exception()
            self._finished.emit(callback, None if error else future.result(), error)
        self.core.run(coroutine).add_done_callback(done)
