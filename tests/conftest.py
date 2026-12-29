import asyncio
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lumicontrol.core.lighting_manager import LightingManager
from lumicontrol.core.profile_manager import ProfileManager
from lumicontrol.core.settings_manager import SettingsManager
from lumicontrol.devices.mock_device import create_mock_adapters


async def until(condition, timeout=3.0):
    """Wait for a condition instead of sleeping for a fixed time."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        await asyncio.sleep(0.005)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMICONTROL_DATA_DIR", str(tmp_path))


@pytest.fixture
def make_manager(tmp_path):
    def make(prepare=None, adapters=None):
        settings = SettingsManager(tmp_path)
        if prepare:
            prepare(settings.settings)
        adapters = adapters or create_mock_adapters()
        for adapter in adapters:
            adapter.latency = 0.001
            adapter.retry_initial, adapter.retry_max, adapter.poll_interval = 0.02, 0.05, 0.02
        return LightingManager(tmp_path, settings, ProfileManager(tmp_path), adapters, mock=True)
    return make


@pytest.fixture
async def manager(make_manager):
    result = make_manager()
    result.start()
    await until(lambda: all(r.connection.value == "connected" for r in result.runtimes))
    yield result
    await result.stop()
