import asyncio
import time

import pytest
from conftest import until
from fake_openrgb import FakeServer, board, make_device
from openrgb.utils import DeviceType

from lumicontrol.core.color import RGB
from lumicontrol.core.effects import Effect
from lumicontrol.core.lighting_state import Connection, Group, Target, Tuning
from lumicontrol.core.settings_manager import Settings
from lumicontrol.devices.base_device import DeviceError, NotConfigured
from lumicontrol.devices.openrgb_controller import OpenRGBAdapter

ORANGE = Target(True, RGB(200, 100, 0), 50)
SCALED = bytes((100, 50, 0, 0))


@pytest.fixture
def server():
    fake = FakeServer([board(), make_device("RAM", DeviceType.DRAM, [("DRAM", 4)], location="I2C: x", brightness=80),
                       make_device("Keys", DeviceType.KEYBOARD, [("Keyboard", 5)])])
    yield fake
    fake.stop()


@pytest.fixture
async def adapter(server):
    settings = Settings(openrgb_port=server.port)
    result = OpenRGBAdapter(lambda: settings)
    result.settings = settings
    result.infos = await result.connect()
    yield result
    await result.close()


async def test_detection_and_capabilities(adapter):
    main, ram, keys = adapter.infos
    assert [d.group for d in adapter.infos] == [Group.PC, Group.PC, Group.KEYBOARD]
    assert main.vid_pid == "0B05:19AF" and main.connection == "USB"
    assert main.caps.hardware_save and not ram.caps.hardware_save
    assert ram.caps.native_brightness and ram.connection == "SMBus / I2C"
    assert "Addressable 2" in main.note, "a zone without LEDs must be reported, not resized"


async def test_connecting_is_fast_and_read_only(server):
    started = time.monotonic()
    adapter = OpenRGBAdapter(lambda: Settings(openrgb_port=server.port))
    await adapter.connect()
    assert time.monotonic() - started < 2
    assert set(server.kinds()) <= {50}, "only the client name may be sent"
    await adapter.close()


async def test_apply_scales_base_color(adapter, server):
    await adapter.apply({Group.PC: ORANGE})
    await until(lambda: server.kinds().count(1051) == 3)
    zones = [p for p in server.packets if p[0] == 1051 and p[1] == 0]
    assert zones[0][2].endswith(SCALED * 2) and zones[1][2].endswith(SCALED * 3)
    assert not any(p[1] == 2 for p in server.packets if p[0] != 50), "keyboard was not targeted"
    assert 1000 not in server.kinds(), "zones must never be resized"
    assert 1102 not in server.kinds(), "nothing may be saved to the device"


async def test_mode_is_switched_only_once(adapter, server):
    for _ in range(3):
        await adapter.apply({Group.KEYBOARD: ORANGE})
    await until(lambda: server.kinds().count(1051) == 3)
    assert server.kinds().count(1101) == 1


async def test_off_is_black(adapter, server):
    await adapter.apply({Group.KEYBOARD: Target(False, RGB(200, 100, 0), 50)})
    await until(lambda: 1051 in server.kinds())
    assert server.packets[-1][2].endswith(bytes(4) * 5)


async def test_disabled_devices_and_zones_are_untouched(adapter, server):
    main, ram, _ = adapter.infos
    adapter.settings.openrgb_disabled = [ram.key, main.zones[0].key]
    await adapter.apply({Group.PC: ORANGE})
    await until(lambda: 1051 in server.kinds())
    sent = [p for p in server.packets if p[0] == 1051]
    assert len(sent) == 1 and sent[0][2].endswith(SCALED * 3)


async def test_zone_override(adapter, server):
    adapter.settings.openrgb_overrides = {adapter.infos[0].zones[1].key: "#0000FF"}
    await adapter.apply({Group.PC: ORANGE})
    await until(lambda: server.kinds().count(1051) == 3)
    zones = [p[2] for p in server.packets if p[0] == 1051 and p[1] == 0]
    assert zones[0].endswith(SCALED * 2) and zones[1].endswith(bytes((0, 0, 128, 0)) * 3)


async def test_zone_tuning_with_shared_color(adapter, server):
    """Fans on one header are darkened while the rest of the board keeps the group look."""
    board = adapter.infos[0]
    adapter.settings.set_tuning("pc", Tuning(level=50))
    adapter.settings.set_tuning(board.zones[1].key, Tuning(tone=-50, level=80))
    await adapter.apply({Group.PC: Target(True, RGB(200, 100, 0), 50, base=(RGB(200, 100, 0), 100))})
    await until(lambda: server.kinds().count(1051) == 3)
    zones = [p[2] for p in server.packets if p[0] == 1051 and p[1] == 0]
    assert zones[0].endswith(bytes((100, 50, 0, 0)) * 2)
    assert zones[1].endswith(bytes((80, 40, 0, 0)) * 3)      # 100 % * 80 % of the half-dark colour


async def test_tuned_zone_does_not_flash_during_fade(adapter, server):
    from lumicontrol.core.synchronization import _between
    adapter.settings.openrgb_overrides = {adapter.infos[0].zones[1].key: "#0000FF"}
    dim = Target(True, RGB(200, 0, 0), 10, base=(RGB(200, 0, 0), 10))
    await adapter.apply({Group.PC: _between(dim, Target(True, RGB(0, 200, 0), 10, base=(RGB(0, 200, 0), 10)), .5)})
    await until(lambda: server.kinds().count(1051) == 3)
    zone = [p[2] for p in server.packets if p[0] == 1051 and p[1] == 0][1]
    assert zone.endswith(bytes((0, 0, 26, 0)) * 3)


def leds(packet):
    return [tuple(packet[i:i + 3]) for i in range(10, len(packet), 4)]


async def test_wave_differs_per_led_and_respects_tuning(adapter, server):
    zones = adapter.infos[0].zones
    adapter.settings.openrgb_overrides = {zones[0].key: "#0000FF"}
    adapter.settings.set_tuning(zones[1].key, Tuning(level=50))
    look = Target(True, RGB(255, 255, 255), 100, base=(RGB(255, 255, 255), 100), effect=Effect("wave", 5))
    await adapter.apply({Group.PC: look, Group.KEYBOARD: look})
    await until(lambda: server.kinds().count(1051) == 4)
    own, wave = [leds(p[2]) for p in server.packets if p[0] == 1051 and p[1] == 0]
    assert own == [(0, 0, 255)] * 2, "a zone with its own colour stays as it is"
    assert len(set(wave)) == 3 and all(max(c) in (127, 128) for c in wave)
    assert len(set(leds(next(p[2] for p in server.packets if p[0] == 1051 and p[1] == 2)))) == 5


async def test_animation_never_sets_modes_or_saves(adapter, server):
    look = Target(True, RGB(255, 0, 0), 100, base=(RGB(255, 0, 0), 100), effect=Effect("cycle", 3))
    adapter.settings.openrgb_modes = {adapter.infos[0].key: "Static"}       # mode based, must stay still
    await adapter.apply({Group.PC: look})
    for _ in range(12):
        await adapter.animate({Group.PC: look})
        await asyncio.sleep(0.01)
    assert server.kinds().count(1101) == 2 and 1102 not in server.kinds()      # one switch per device
    assert not [p for p in server.packets if p[0] == 1051 and p[1] == 0]
    assert len([p for p in server.packets if p[0] == 1051 and p[1] == 1]) > 8


async def test_slow_openrgb_does_not_build_up_a_queue(adapter, server):
    server.delay = 0.01
    look = Target(True, RGB(255, 0, 0), 100, base=(RGB(255, 0, 0), 100), effect=Effect("wave", 3))
    await adapter.apply({Group.PC: look})
    for _ in range(20):
        await adapter.animate({Group.PC: look})
    server.packets.clear()
    started = time.monotonic()
    await adapter.apply({Group.PC: Target(False, RGB(0, 0, 0), 0)})
    await until(lambda: any(not any(p[2][10:]) for p in server.packets if p[0] == 1051 and p[1] == 1))
    assert time.monotonic() - started < 0.4


def test_led_positions_follow_the_keyboard_layout():
    from types import SimpleNamespace

    from lumicontrol.devices.openrgb_controller import positions
    keys = SimpleNamespace(leds=[0] * 4, matrix_map=[[0, None, 1, None], [2, None, None, 3]])
    assert positions(keys) == [0, .5, 0, .75]
    assert positions(SimpleNamespace(leds=[0] * 4, matrix_map=None)) == [0, .25, .5, .75]


async def test_effect_mode_selected_by_user(adapter, server):
    adapter.settings.openrgb_modes = {adapter.infos[2].key: "Direct"}
    await adapter.apply({Group.KEYBOARD: ORANGE})
    adapter.settings.openrgb_modes = {adapter.infos[2].key: "Rainbow"}
    await adapter.apply({Group.KEYBOARD: ORANGE})
    await until(lambda: server.kinds().count(1101) == 2)


async def test_explicit_hardware_save(adapter, server):
    await adapter.save_to_hardware(adapter.infos[0].key, ORANGE)
    await until(lambda: 1102 in server.kinds())
    saved = next(p for p in server.packets if p[0] == 1102)
    assert saved[1] == 0 and saved[2].endswith(SCALED) and b"Static" in saved[2]
    with pytest.raises(DeviceError):
        await adapter.save_to_hardware(adapter.infos[1].key, ORANGE)


async def test_health_check_detects_changes(adapter, server):
    await adapter.read()
    server.notify_list_changed()
    await asyncio.sleep(0.05)
    with pytest.raises(DeviceError):
        await adapter.read()


async def test_unavailable_server_explains_what_to_do():
    adapter = OpenRGBAdapter(lambda: Settings(openrgb_port=1))
    with pytest.raises(DeviceError, match="Start Server"):
        await adapter.connect()


async def test_disabled_integration():
    with pytest.raises(NotConfigured):
        await OpenRGBAdapter(lambda: Settings(openrgb_enabled=False)).connect()


async def test_full_reconnect_cycle(make_manager):
    server = FakeServer([board()])
    holder = {}
    adapter = OpenRGBAdapter(lambda: holder["m"].settings)
    manager = holder["m"] = make_manager(lambda s: setattr(s, "openrgb_port", server.port), [adapter])
    manager.start()
    status = lambda: manager.snapshot().status[Group.PC].connection
    await until(lambda: status() is Connection.CONNECTED)
    manager.set_global_color(RGB(0, 255, 0))
    await until(lambda: 1051 in server.kinds())
    server.stop()
    await until(lambda: status() is Connection.DISCONNECTED, 6)
    again = FakeServer([board()], server.port)
    await until(lambda: 1051 in again.kinds(), 8)      # colour returns by itself
    assert status() is Connection.CONNECTED
    await manager.stop()
    again.stop()
