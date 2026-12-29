"""Small helpers for safe JSON persistence of non-sensitive data."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
MAX_FILE_SIZE = 1_000_000


def data_dir(mock: bool = False) -> Path:
    """Return ``%LOCALAPPDATA%\\LumiControl`` (mock mode uses a subfolder)."""
    override = os.environ.get("LUMICONTROL_DATA_DIR")
    base = Path(override) if override else Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LumiControl"
    return base / "mock" if mock else base


def write_json(path: Path, data: Any) -> None:
    """Write atomically so a crash or power loss never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def read_json(path: Path) -> Any:
    """Read JSON; raises ``ValueError`` for damaged or oversized files."""
    if path.stat().st_size > MAX_FILE_SIZE:
        raise ValueError("File is too large")
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
        raise ValueError("File is not valid JSON") from error


def load_or_none(path: Path) -> Any:
    """Read JSON or return None; a damaged file is kept aside as ``.bad``."""
    try:
        return read_json(path)
    except FileNotFoundError:
        return None
    except (ValueError, OSError) as error:
        log.warning("Cannot read %s: %s; using defaults", path.name, error)
        try:
            os.replace(path, path.with_suffix(".bad"))
        except OSError:
            pass
        return None
