"""Tapo adapter against a stand-in that mirrors the python-kasa device interface."""
import asyncio
from types import SimpleNamespace

import pytest
from conftest import until
from kasa import Module
from kasa.exceptions import AuthenticationError, DeviceError as KasaDeviceError, KasaException, UnsupportedEncryptionError

from lumicontrol.core.color import RGB
from lumicontrol.core.effects import Effect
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


class FakeSequences(FakeEffect):
    has_custom_effects = True

    def __init__(self):
        super().__init__()
        self.sent, self.error = [], None

    async def set_custom_effect(self, data):
        if self.error:
            raise self.error
        self.sent.append(data)
        self.effect = data["name"]

    async def set_brightness(self, value):
        self.sent.append(value)


def cycle(level=80, colors=(), seconds=60, kind="cycle"):
    return {Group.TAPO: Target(True, RGB(255, 0, 0), level, base=(RGB(255, 0, 0), level),
                               effect=Effect(kind, seconds, colors))}


async def test_effect_is_blended_by_the_strip(strip, make_manager):
    """Single colours once a second jump, so the strip gets the whole effect once."""
    effects = strip.effect = strip.modules[Module.LightEffect] = FakeSequences()
    adapter, _ = make()
    manager = make_manager(adapters=[DeferredLike(adapter)])
    manager.start()
    await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.CONNECTED)
    manager.set_global_effect(Effect("cycle", 60))
    await until(lambda: effects.sent)
    await asyncio.sleep(.4)
    data, = effects.sent
    assert (data["type"], data["transition"], data["duration"], data["enable"]) == ("sequence", 5000, 0, 1)
    assert sorted(h for h, _s, _v in data["sequence"]) == list(range(0, 360, 30))
    assert not strip.light.states, "no single colours in between"
    manager.set_global_brightness(33)
    await until(lambda: effects.sent[-1] == 33)       # dimming does not restart the effect
    strip.is_on = False                                 # switched off in the Tapo app
    manager.runtimes[0].last_command = 0
    await until(lambda: not manager.snapshot().groups[Group.TAPO].power)
    await asyncio.sleep(.2)
    assert len(effects.sent) == 2 and not strip.is_on
    manager.set_global_color(RGB(0, 0, 255))
    manager.set_all_power(True)
    await until(lambda: strip.light.states and strip.light.states[-1].hue == 240)
    assert effects.effect == "Off"
    await manager.stop()


async def test_own_colours_and_start_from_dark(strip):
    effects = strip.effect = strip.modules[Module.LightEffect] = FakeSequences()
    adapter, _ = make()
    await adapter.connect()
    await adapter.apply({Group.TAPO: Target(False, RGB(0, 0, 0), 1)})
    await adapter.apply(cycle(colors=(RGB(255, 0, 0), RGB(0, 0, 255)), seconds=600))
    data, first = effects.sent[0], strip.light.states[-1]
    assert [0, 100, 100] in data["sequence"] and [240, 100, 100] in data["sequence"] and [300, 100, 50] in data["sequence"]
    assert len(data["sequence"]) == 12 and data["transition"] == 50000 and data["brightness"] == 80
    assert first.light_on and [first.hue, first.saturation] == data["sequence"][0][:2]
    await adapter.apply(cycle(kind="breathe", seconds=8))
    assert sorted(v for _h, _s, v in effects.sent[-1]["sequence"]) == [12, 100] and effects.sent[-1]["transition"] == 4000


async def test_refused_effect_falls_back_to_single_colours(strip):
    effects = strip.effect = strip.modules[Module.LightEffect] = FakeSequences()
    adapter, _ = make()
    await adapter.connect()
    assert adapter.runs_effects
    effects.error = KasaDeviceError("no")
    await adapter.apply(cycle())
    assert not adapter.runs_effects and strip.light.states
    await adapter.connect()
    effects.error = AuthenticationError("expired")
    with pytest.raises(AuthenticationFailed):
        await adapter.apply(cycle())


async def test_real_library_accepts_the_program(monkeypatch):
    """Run python-kasa's own module, only the network call is replaced."""
    from kasa.smart.modules.lightstripeffect import LightStripEffect
    sent = {}

    async def call(self, method, params):
        sent[method] = params
    monkeypatch.setattr(LightStripEffect, "call", call)
    module = LightStripEffect.__new__(LightStripEffect)
    assert module.has_custom_effects
    target = cycle()[Group.TAPO]
    await LightStripEffect.set_custom_effect.__wrapped__(module, tapo_controller.sequence_of(target.effect, target, 0))
    data = sent["set_lighting_effect"]
    assert len(data["sequence"]) == 12 and all(isinstance(v, int) for color in data["sequence"] for v in color)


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
