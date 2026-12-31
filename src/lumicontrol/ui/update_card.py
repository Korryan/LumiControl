"""Card that checks, downloads and installs a new version on request."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton

from .. import __version__
from ..services import updater
from .widgets import Card, label, row

log = logging.getLogger(__name__)


class UpdateCard(Card):
    quit_requested = Signal()
    _progress = Signal(str, int)
    _finished = Signal(str, object)     # message, folder of the unpacked version or None

    def __init__(self) -> None:
        super().__init__()
        self._text = label("Kontroluje se jen po kliknutí. Nová verze se stáhne z GitHubu.", "muted", wrap=True)
        self._button = QPushButton()
        self._ready: Path | None = None
        self.body.addLayout(row(label(f"Verze {__version__}", "value"), None, self._button))
        self.body.addWidget(self._text)
        self._button.clicked.connect(self._clicked)
        self._progress.connect(lambda version, percent: self._text.setText(f"Stahuji verzi {version}: {percent} %"))
        self._finished.connect(self._show_result)
        self._offer(None)

    def _offer(self, ready: Path | None) -> None:
        self._ready = ready
        self._button.setText("Nainstalovat a restartovat" if ready else "Zkontrolovat aktualizace")
        self._button.setObjectName("primary" if ready else "")
        self._button.style().polish(self._button)
        self._button.setEnabled(True)

    def _clicked(self) -> None:
        if self._ready:
            self._install(self._ready)
        else:
            self.check()

    def check(self) -> None:
        if self._ready or not self._button.isEnabled():
            return
        self._button.setEnabled(False)
        self._text.setText("Hledám novou verzi…")
        threading.Thread(target=self._work, name="update", daemon=True).start()

    def _work(self) -> None:
        """Runs outside the UI thread, so it only emits signals."""
        message, ready = "", None
        try:
            release = updater.check()
            if release is None:
                message = "Máte nejnovější verzi."
            else:
                updater.install_dir()       # find out before downloading
                ready = updater.download(release, self._reporter(release.version))
                message = (f"Verze {release.version} je stažená. LumiControl se při instalaci na chvíli zavře a sám "
                           "se znovu spustí. Nastavení, profily i přihlášení zůstanou.")
        except updater.UpdateError as error:
            message = str(error)
        except Exception as error:
            log.warning("Update failed: %s", type(error).__name__)
            message = "Aktualizace se nepodařila. Zkuste to později."
        try:
            self._finished.emit(message, ready)
        except RuntimeError:        # the application is closing
            pass

    def _reporter(self, version: str) -> Callable[[int], None]:
        last = -1

        def report(percent: int) -> None:
            nonlocal last
            if percent != last:
                last = percent
                self._progress.emit(version, percent)
        return report

    def _show_result(self, message: str, ready: Path | None) -> None:
        self._text.setText(message)
        self._offer(ready)

    def _install(self, unpacked: Path) -> None:
        try:
            updater.start_installation(unpacked)
        except updater.UpdateError as error:
            self._text.setText(str(error))
            self._offer(None)
            return
        self._button.setEnabled(False)
        self._text.setText("Instaluji…")
        self.quit_requested.emit()
