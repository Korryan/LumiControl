"""Updates from the project's GitHub releases, only when the user asks.

Nothing is contacted or downloaded automatically. The archive must come from
this project's releases over HTTPS and match the SHA-256 that GitHub reports.
That detects damaged or swapped files, not a compromised GitHub account.

A running program cannot replace itself, so the unpacked new version is
started with ``--apply-update``. It waits for the old one to exit, swaps the
two entries that belong to the application and starts the result. Other files
in the folder are never touched, and a failed swap is rolled back.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .. import __version__
from ..core.storage import data_dir

log = logging.getLogger(__name__)
LATEST = "https://api.github.com/repos/Korryan/LumiControl/releases/latest"
DOWNLOADS = "https://github.com/Korryan/LumiControl/releases/download/"
MAX_SIZE = 300_000_000
MAX_UNPACKED = 1_000_000_000
EXE, LIBRARIES = "LumiControl.exe", "_internal"
ENTRIES = (EXE, LIBRARIES)
NEW, OLD = ".update-new", ".update-old"
_folder_lock = threading.Lock()       # cleaning after the last update must not delete a new download


class UpdateError(Exception):
    """Message for the user."""


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    sha256: str


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise UpdateError("Server přesměroval stahování na nezabezpečenou adresu.")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "LumiControl"})
    return urllib.request.build_opener(_HttpsOnly).open(request, timeout=15)


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def parse_release(data: object, current: str) -> Release | None:
    """The release if it is newer than the current version, otherwise None."""
    try:
        match = re.fullmatch(r"v(\d{1,4}\.\d{1,4}\.\d{1,4})", data["tag_name"])
        if match is None:
            raise ValueError
        version = match[1]
        if _numbers(version) <= _numbers(current):
            return None
        name = f"LumiControl-{version}-win64.zip"
        asset = next(a for a in data["assets"] if a["name"] == name)
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", asset["digest"])
        size = int(asset["size"])
        if digest is None or asset["browser_download_url"] != f"{DOWNLOADS}v{version}/{name}" or not 0 < size <= MAX_SIZE:
            raise ValueError
        return Release(version, asset["browser_download_url"], size, digest[1])
    except (KeyError, TypeError, ValueError, StopIteration) as error:
        raise UpdateError("Informace o nové verzi nejsou úplné. Zkuste to později.") from error


def check(current: str = __version__) -> Release | None:
    try:
        with _open(LATEST) as response:
            data = json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as error:
        raise UpdateError("GitHub teď odmítá další dotazy. Zkuste to za hodinu." if error.code in (403, 429)
                          else f"GitHub vrátil chybu {error.code}. Zkuste to později.") from error
    except (OSError, ValueError) as error:
        raise UpdateError("Nepodařilo se spojit s GitHubem. Zkontrolujte připojení k internetu.") from error
    return parse_release(data, current)


# -- download --------------------------------------------------------------------
def work_dir() -> Path:
    return data_dir() / "update"


def install_dir() -> Path:
    """Folder of the packaged application; raises if it cannot be updated."""
    folder = Path(sys.executable).parent
    if not getattr(sys, "frozen", False) or not all((folder / name).exists() for name in ENTRIES):
        raise UpdateError("Aktualizovat jde jen hotovou aplikaci, ne spuštění ze zdrojového kódu.")
    probe = folder / f"write-test{NEW}"
    try:
        probe.touch()
        probe.unlink()
    except OSError as error:
        raise UpdateError(f"Do složky {folder} nejde zapisovat. Přesuňte aplikaci do své složky, například "
                          "do Dokumentů.") from error
    return folder


def download(release: Release, progress: Callable[[int], None]) -> Path:
    """Download, verify and unpack; returns the folder of the new version."""
    with _folder_lock:
        return _download(release, progress)


def _download(release: Release, progress: Callable[[int], None]) -> Path:
    folder = work_dir()
    archive = folder / "update.zip"
    try:
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        digest, done = hashlib.sha256(), 0
        with _open(release.url) as response, open(archive, "wb") as output:
            while block := response.read(1 << 18):
                done += len(block)
                if done > release.size:
                    break
                output.write(block)
                digest.update(block)
                progress(done * 100 // release.size)
        if done != release.size or digest.hexdigest() != release.sha256:
            raise UpdateError("Stažený soubor je poškozený, proto se nepoužil. Zkuste to znovu.")
        unpack(archive, folder / release.version)
        archive.unlink()
        return folder / release.version / "LumiControl"
    except (UpdateError, OSError, zipfile.BadZipFile) as error:
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(error, UpdateError):
            raise
        raise UpdateError("Stažení se nepodařilo. Zkontrolujte připojení k internetu a volné místo na disku.") from error


def unpack(archive: Path, target: Path) -> None:
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        for item in members:
            parts = PurePosixPath(item.filename).parts
            if (len(parts) < 2 or parts[0] != "LumiControl" or parts[1] not in ENTRIES or ".." in parts
                    or any(c in item.filename for c in ':\\')):
                raise UpdateError("Balíček nové verze má neočekávaný obsah, proto se nepoužil.")
        if sum(item.file_size for item in members) > MAX_UNPACKED:
            raise UpdateError("Balíček nové verze je příliš velký, proto se nepoužil.")
        source.extractall(target)
    if not all((target / "LumiControl" / name).exists() for name in ENTRIES):
        raise UpdateError("V balíčku nové verze chybí část aplikace, proto se nepoužil.")


# -- installation -------------------------------------------------------------------
def _start(program: Path, *arguments: str) -> None:
    # A PyInstaller program started by another one must not reuse its unpacked libraries.
    environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(program), *arguments], cwd=program.parent, env=environment, close_fds=True)


def start_installation(unpacked: Path) -> None:
    """Start the new version as the installer. The caller must quit right after."""
    target = install_dir()
    try:
        _start(unpacked / EXE, "--apply-update", str(target), "--wait-for", str(os.getpid()))
    except OSError as error:
        raise UpdateError("Novou verzi se nepodařilo spustit. Mohl ji zablokovat antivirus.") from error


def swap(source: Path, target: Path, attempts: int = 20) -> None:
    """Replace the application in ``target``; on any failure the old one is put back."""
    for name in ENTRIES:
        _remove(target / (name + NEW))
        _remove(target / (name + OLD))
    try:
        shutil.copytree(source / LIBRARIES, target / (LIBRARIES + NEW))
        shutil.copy2(source / EXE, target / (EXE + NEW))
        moved: list[tuple[Path, Path]] = []
        try:
            for name in ENTRIES:
                for old, new in ((target / name, target / (name + OLD)), (target / (name + NEW), target / name)):
                    _rename(old, new, attempts)
                    moved.append((old, new))
        except OSError:
            for old, new in reversed(moved):
                _rename(new, old, attempts)
            raise
    finally:
        for name in ENTRIES:
            _remove(target / (name + NEW))


def _rename(old: Path, new: Path, attempts: int) -> None:
    """Antivirus programs hold new or just closed files for a moment."""
    for attempt in range(attempts):
        try:
            os.rename(old, new)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(.25)


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _wait_for_exit(pid: int, seconds: int = 30) -> bool:
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = api.OpenProcess(0x00100000, False, pid)     # SYNCHRONIZE
    if not handle:
        return True
    try:
        return api.WaitForSingleObject(handle, seconds * 1000) == 0
    finally:
        api.CloseHandle(handle)


def apply_update(target: Path, pid: int) -> int:
    """Runs in the new version, started from the download folder."""
    source = Path(sys.executable).parent
    if source == target or not all((target / name).exists() for name in ENTRIES):
        return 2
    stopped = _wait_for_exit(pid)
    try:
        if not stopped:
            raise OSError("the old version is still running")
        swap(source, target)
        failed = False
    except (OSError, shutil.Error) as error:
        log.warning("Update failed: %s", type(error).__name__)
        failed = True
    if stopped:
        _start(target / EXE)
    if failed:
        ctypes.WinDLL("user32").MessageBoxW(
            None, "Aktualizace se nepodařila, zůstává původní verze. Zkuste to znovu, případně novou verzi "
                  "stáhněte ručně.", "LumiControl", 0x30)
    return int(failed)


def clean_up(attempts: int = 20) -> None:
    """Remove what a finished update left behind. The installer may still be exiting."""
    leftovers = [work_dir()]
    if getattr(sys, "frozen", False):
        leftovers += [Path(sys.executable).parent / (name + OLD) for name in ENTRIES]
    with _folder_lock:
        for _ in range(attempts):
            for path in leftovers:
                _remove(path)
            leftovers = [path for path in leftovers if path.exists()]
            if not leftovers:
                return
            time.sleep(.5)
