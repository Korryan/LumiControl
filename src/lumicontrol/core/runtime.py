"""LumiControl Core: the background thread that owns all device communication.

It has no dependency on Qt, so lighting is initialised before the GUI
libraries are even loaded.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import Any

from .lighting_manager import LightingManager

log = logging.getLogger(__name__)


class Core:
    def __init__(self, factory: Callable[[], LightingManager]) -> None:
        self._factory = factory
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self.manager: LightingManager = None  # type: ignore[assignment]
        self._thread = threading.Thread(target=self._run, name="lumicontrol-core", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise RuntimeError("Core failed to start") from self._error

    def _run(self) -> None:
        # The selector loop supports the UDP sockets used by Tapo discovery.
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(self._main())

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        try:
            self.manager = self._factory()
            self.manager.start()
        except BaseException as error:
            self._error = error
            self._ready.set()
            return
        self._ready.set()
        await self._stop.wait()
        await self.manager.stop()

    def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Run a synchronous manager method on the core thread."""
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(lambda: function(*args, **kwargs))

    def run(self, coroutine: Coroutine[Any, Any, Any]) -> Future:
        """Run a coroutine on the core thread and return its future."""
        assert self._loop is not None
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop)

    def stop(self, timeout: float = 5.0) -> None:
        if self._loop and self._stop and self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(timeout)
