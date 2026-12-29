"""Tapo credentials stored exclusively in Windows Credential Manager."""
from __future__ import annotations

import json
import logging
from typing import Any

from .logging_setup import register_secret

log = logging.getLogger(__name__)
SERVICE = "LumiControl/Tapo"
ACCOUNT = "tapo-account"


class SecureStorageUnavailable(Exception):
    """No trusted credential store; only a session login is possible."""


def _windows_vault() -> Any:
    """Instantiate the vault backend explicitly.

    ``keyring.get_keyring()`` is not used because its choice can be redirected
    by a config file or environment variable to an insecure backend.
    """
    try:
        from keyring.backends.Windows import WinVaultKeyring
        if WinVaultKeyring.priority <= 0:
            raise RuntimeError("Windows vault backend is not viable")
        return WinVaultKeyring()
    except Exception as error:
        raise SecureStorageUnavailable from error


class CredentialManager:
    def __init__(self, backend_factory=_windows_vault) -> None:
        self._backend_factory = backend_factory
        self._session: tuple[str, str] | None = None

    @property
    def secure_storage_available(self) -> bool:
        try:
            self._backend_factory()
            return True
        except SecureStorageUnavailable:
            return False

    def get(self) -> tuple[str, str] | None:
        if self._session is None:
            try:
                raw = self._backend_factory().get_password(SERVICE, ACCOUNT)
                data = json.loads(raw) if raw else None
                if isinstance(data, dict) and isinstance(data.get("u"), str) and isinstance(data.get("p"), str):
                    self._session = (data["u"], data["p"])
            except Exception as error:
                log.warning("Stored Tapo credentials cannot be read (%s)", type(error).__name__)
        if self._session:
            for secret in self._session:
                register_secret(secret)
        return self._session

    def store(self, username: str, password: str, remember: bool) -> None:
        """Keep credentials for this session and optionally in the vault.

        Raises :class:`SecureStorageUnavailable` if saving fails; the session
        login still works and nothing is ever written elsewhere.
        """
        register_secret(username)
        register_secret(password)
        self._session = (username, password)
        if remember:
            try:
                self._backend_factory().set_password(SERVICE, ACCOUNT, json.dumps({"u": username, "p": password}))
            except SecureStorageUnavailable:
                raise
            except Exception as error:
                log.warning("Credential Manager refused to store the entry (%s)", type(error).__name__)
                raise SecureStorageUnavailable from None

    def delete(self) -> None:
        self._session = None
        try:
            self._backend_factory().delete_password(SERVICE, ACCOUNT)
        except Exception as error:
            log.debug("Nothing to delete from the vault (%s)", type(error).__name__)
