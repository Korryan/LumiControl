"""Optional rotating log with redaction of sensitive values."""
from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_secrets: set[str] = set()
_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"(?i)(password|passwd|heslo|token|credentials?(?:_hash)?|secret)([\"']?\s*[=:]\s*)([\"'][^\"']*[\"']|\S+)"),
     r"\1\2<redacted>"),
    (re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"), "<mac>"),
]


def register_secret(value: str) -> None:
    if len(value) >= 3:
        _secrets.add(value)


def redact(text: str) -> str:
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Redacts the final text, so tracebacks are covered as well."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(folder: Path, enabled: bool) -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(logging.INFO)
    # Third-party debug output may include protocol payloads.
    for name in ("kasa", "aiohttp", "keyring", "asyncio"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if enabled:
        folder.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(folder / "lumicontrol.log", maxBytes=512_000, backupCount=3,
                                                       encoding="utf-8")
        handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    else:
        handler = logging.NullHandler()
    root.addHandler(handler)
    sys.excepthook = lambda kind, error, trace: logging.getLogger("crash").critical(
        "Unhandled exception", exc_info=(kind, error, trace))
