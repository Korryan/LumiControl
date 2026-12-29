"""Tapo adapter against a stand-in that mirrors the python-kasa device interface."""
from types import SimpleNamespace

import pytest
from conftest import until
from kasa import Module
from kasa.exceptions import AuthenticationError, KasaException, UnsupportedEncryptionError

from lumicontrol.core.color import RGB
from lumicontrol.core.lighting_state import Connection, Group, Target
from lumicontrol.core.settings_manager import Settings
from lumicontrol.devices import tapo_controller
from lumicontrol.devices.base_device import AuthenticationFailed, DeviceError, NotConfigured
from lumicontrol.devices.tapo_controller import TapoAdapter


class FakeLight:
    def __init__(self, device):
        self.device, self.features = device, {"hsv", "brightness"}
        self.hsv, self.brightness = SimpleNamespace(hue=30, saturation=90, value=40), 40
        self.states = []

    def has_feature(self, name):
        return name in self.features

    async def set_state(self, state):
        self.states.append(state)
        self.device.is_on = state.light_on


class FakeEffect:
    LIGHT_EFFECTS_OFF = "Off"

    def __init__(self):
        self.effect = "Off"

    async def set_effect(self, name):
        self.effect = name


class FakeStrip:
    alias, model, is_on = "Stůl", "L900-5", True

    def __init__(self):
        self.error = None
        self.light, self.effect = FakeLight(self), FakeEffect()
        self.modules = {Module.Light: self.light, Module.LightEffect: self.effect}
        self.config = SimpleNamespace(connection_type=SimpleNamespace(to_dict=lambda: {
            "device_family": "SMART.TAPOBULB", "encryption_type": "KLAP", "login_version": 2, "https": False}))

    async def update(self):
        if self.error:
            raise self.error

    async def disconnect(self):
        pass


def DeferredLike(adapter):
    """The wrapper used by the application."""
    from lumicontrol.devices.base_device import DeferredAdapter

    class Fast(DeferredAdapter):
        poll_interval = 0.02
    return Fast("Tapo", (Group.TAPO,), lambda: adapter, lambda: None)


@pytest.fixture
def strip(monkeypatch):
    fake = FakeStrip()
    fake.calls = []

    async def discover_single(host, **kwargs):
        fake.calls.append("discover")
        return fake

    async def connect(*, config):
        fake.calls.append("connect")
        return fake
    monkeypatch.setattr(tapo_controller.Discover, "discover_single", discover_single)
    monkeypatch.setattr(tapo_controller.Device, "connect", connect)
    return fake


def make(credentials=("a@b.cz", "pw")):
    settings = Settings(tapo_enabled=True, tapo_host="192.168.1.9")
    return TapoAdapter(lambda: settings, lambda: credentials, lambda: None), settings


async def test_connect_remembers_only_protocol(strip):
    adapter, settings = make()
    info, = await adapter.connect()
    assert info.name == "Stůl" and "L900-5" in info.note
    assert set(settings.tapo_connection) == {"device_family", "encryption_type", "login_version", "https"}
    await adapter.connect()
    assert strip.calls == ["discover", "connect"]


async def test_color_is_one_request(strip):
    adapter, _ = make()
    await adapter.connect()
    await adapter.apply({Group.TAPO: Target(True, RGB(0, 0, 255), 60)})
    state, = strip.light.states
    assert (state.light_on, state.hue, state.saturation, state.brightness, state.color_temp) == (True, 240, 100, 60, 0)


async def test_off_does_not_touch_color(strip):
    adapter, _ = make()
    await adapter.connect()
    await adapter.apply({Group.TAPO: Target(False, RGB(0, 0, 255), 60)})
    state, = strip.light.states
    assert state.light_on is False and state.hue is None and state.brightness is None


async def test_running_effect_is_stopped_first(strip):
    adapter, _ = make()
    await adapter.connect()
    strip.effect.effect = "Aurora"
    await adapter.apply({Group.TAPO: Target(True, RGB(255, 0, 0), 10)})
    assert strip.effect.effect == "Off" and strip.light.states


async def test_read(strip):
    adapter, _ = make()
    await adapter.connect()
    reading = (await adapter.read())[Group.TAPO]
    assert reading.power and reading.brightness == 40 and reading.color.r == 255


async def test_not_configured_and_missing_login():
    with pytest.raises(NotConfigured):
        await TapoAdapter(Settings, lambda: None, lambda: None).connect()
    adapter, _ = make(credentials=None)
    with pytest.raises(AuthenticationFailed):
        await adapter.connect()


@pytest.mark.parametrize("error, kind, text", [
    (AuthenticationError("secret detail"), AuthenticationFailed, "třetích stran"),
    (UnsupportedEncryptionError("x", encryption_type="TPAP", host="h"), DeviceError, "TPAP.*Heslem to není"),
    (KasaException("secret detail"), DeviceError, "neodpovídá")])
async def test_errors_are_translated_without_details(strip, error, kind, text):
    adapter, _ = make()
    strip.error = error
    with pytest.raises(kind, match=text) as caught:
        await adapter.connect()
    assert "secret" not in str(caught.value)


async def test_wrong_password_is_not_retried(strip, make_manager):
    adapter, settings = make()
    strip.error = AuthenticationError("no")
    type(adapter).poll_interval, original = property(lambda _s: 0.02, lambda _s, _v: None), type(adapter).poll_interval
    try:
        manager = make_manager(adapters=[adapter])
        manager.start()
        await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.AUTH_FAILED)
        import asyncio
        await asyncio.sleep(0.3)
        assert len(strip.calls) == 1
        strip.error = None
        manager.reconnect_adapter("Tapo")
        await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.CONNECTED)
        await manager.stop()
    finally:
        type(adapter).poll_interval = original


async def test_unsupported_encryption_recovers_without_user(strip, make_manager):
    """After the setting is changed in the Tapo app the strip connects by itself."""
    adapter, _ = make()
    strip.error = UnsupportedEncryptionError("x", encryption_type="TPAP", host="h")
    manager = make_manager(adapters=[DeferredLike(adapter)])
    manager.start()
    await until(lambda: "TPAP" in manager.snapshot().status[Group.TAPO].message)
    assert manager.snapshot().status[Group.TAPO].connection is Connection.DISCONNECTED
    strip.error = None
    await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.CONNECTED)
    await manager.stop()


async def test_slow_integration_does_not_delay_others(make_manager):
    """The strip library loads in the background while PC lighting already works."""
    import time

    from lumicontrol.core.color import WHITE
    from lumicontrol.core.lighting_state import DeviceInfo
    from lumicontrol.devices.base_device import DeferredAdapter
    from lumicontrol.devices.mock_device import MockAdapter

    ready = {"on": False}

    def load():
        time.sleep(0.5)
        return MockAdapter("strip", [DeviceInfo("s", "Strip", Group.TAPO)])
    pc = MockAdapter("pc", [DeviceInfo("p", "PC", Group.PC)])
    strip = DeferredAdapter("Tapo", (Group.TAPO,), load, lambda: None if ready["on"] else "nenastaveno")
    manager = make_manager(adapters=[pc])
    from lumicontrol.core.synchronization import AdapterRuntime
    manager.runtimes.append(AdapterRuntime(strip, on_status=lambda _r: manager._changed(save=False),
                                           on_connected=manager._on_connected, on_reading=manager._on_reading,
                                           on_applied=manager._on_applied))
    manager.start()
    status = lambda g: manager.snapshot().status[g].connection
    await until(lambda: status(Group.TAPO) is Connection.DISABLED)
    ready["on"] = True
    started = time.monotonic()
    manager.reconnect_adapter("Tapo")
    manager.set_global_color(RGB(255, 0, 0))
    await until(lambda: pc.state[Group.PC].color == RGB(255, 0, 0))
    assert time.monotonic() - started < 0.3
    await until(lambda: status(Group.TAPO) is Connection.CONNECTED)
    assert pc.state[Group.PC].color != WHITE
    await manager.stop()
