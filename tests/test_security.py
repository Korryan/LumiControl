import json
import logging

import pytest

from lumicontrol.services import credential_manager as cm
from lumicontrol.services.credential_manager import CredentialManager, SecureStorageUnavailable
from lumicontrol.services.logging_setup import configure_logging, redact

USER, PASSWORD = "someone@example.com", "S3cret-heslo!"


class FakeVault:
    def __init__(self, fail=False):
        self.data, self.fail = {}, fail

    def get_password(self, service, account):
        return self.data.get((service, account))

    def set_password(self, service, account, value):
        if self.fail:
            raise OSError("vault is locked " + value)
        self.data[service, account] = value

    def delete_password(self, service, account):
        del self.data[service, account]


def unavailable():
    raise SecureStorageUnavailable


def test_store_and_delete():
    vault = FakeVault()
    CredentialManager(lambda: vault).store(USER, PASSWORD, True)
    manager = CredentialManager(lambda: vault)
    assert manager.get() == (USER, PASSWORD)
    manager.delete()
    assert not vault.data and manager.get() is None


def test_session_only_login():
    vault = FakeVault()
    manager = CredentialManager(lambda: vault)
    manager.store(USER, PASSWORD, False)
    assert manager.get() == (USER, PASSWORD) and not vault.data


@pytest.mark.parametrize("factory", [unavailable, lambda: FakeVault(fail=True)])
def test_storage_failure_keeps_session_and_writes_no_file(factory, tmp_path):
    manager = CredentialManager(factory)
    with pytest.raises(SecureStorageUnavailable):
        manager.store(USER, PASSWORD, True)
    assert manager.get() == (USER, PASSWORD)
    assert not list(tmp_path.rglob("*"))


def test_real_backend_is_windows_vault():
    assert type(cm._windows_vault()).__module__ == "keyring.backends.Windows"


def test_nothing_sensitive_in_log(tmp_path):
    manager = CredentialManager(lambda: FakeVault(fail=True))
    configure_logging(tmp_path, True)
    try:
        with pytest.raises(SecureStorageUnavailable):
            manager.store(USER, PASSWORD, True)
        log = logging.getLogger("lumicontrol.test")
        log.warning("login %s with %s", USER, PASSWORD)
        log.warning("password=hunter2 other.person@example.org AA:BB:CC:DD:EE:FF")
        try:
            raise RuntimeError(f"device refused {PASSWORD}")
        except RuntimeError:
            log.exception("failed")
    finally:
        configure_logging(tmp_path, False)
    text = (tmp_path / "lumicontrol.log").read_text("utf-8")
    assert "failed" in text and "RuntimeError" in text
    for secret in (USER, PASSWORD, "hunter2", "other.person", "AA:BB"):
        assert secret not in text


@pytest.mark.parametrize("text", ['{"password": "abc123"}', "password: abc123", "token=abc123"])
def test_redaction_patterns(text):
    assert "abc123" not in redact(text)


def test_logging_is_off_by_default(tmp_path):
    configure_logging(tmp_path, False)
    logging.getLogger("x").error("nothing")
    assert not (tmp_path / "lumicontrol.log").exists()


async def test_settings_state_and_export_have_no_credentials(manager, tmp_path):
    CredentialManager(FakeVault).store(USER, PASSWORD, False)
    manager.settings_manager.save()
    manager.save_state()
    manager.profiles.export_to(tmp_path / "export.json")
    for path in tmp_path.glob("*.json"):
        text = path.read_text("utf-8")
        json.loads(text)
        assert USER not in text and PASSWORD not in text
