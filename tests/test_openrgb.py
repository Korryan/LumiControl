import asyncio
import struct
import time

import pytest
from conftest import until
from fake_openrgb import FakeServer, board, cheap_keyboard, make_device
from openrgb.utils import DeviceType, ModeColors, ModeData, ModeFlags, RGBColor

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
    await until(lambda: server.kinds().count(1050) == 2)
    assert 1051 not in server.kinds(), "zones sent one by one make some devices blink"
    assert next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 0).endswith(SCALED * 5)
    assert not any(p[1] == 2 for p in server.packets if p[0] != 50), "keyboard was not targeted"
    assert 1000 not in server.kinds(), "zones must never be resized"
    assert 1102 not in server.kinds(), "nothing may be saved to the device"


async def test_mode_is_switched_only_once(adapter, server):
    for _ in range(3):
        await adapter.apply({Group.KEYBOARD: ORANGE})
    await until(lambda: server.kinds().count(1050) == 3)
    assert server.kinds().count(1101) == 1


async def test_off_is_black(adapter, server):
    await adapter.apply({Group.KEYBOARD: Target(False, RGB(200, 100, 0), 50)})
    await until(lambda: 1050 in server.kinds())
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
    await until(lambda: 1050 in server.kinds())
    main = next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 0)
    assert main.endswith(SCALED * 2 + bytes((0, 0, 128, 0)) * 3)


async def test_zone_tuning_with_shared_color(adapter, server):
    """Fans on one header are darkened while the rest of the board keeps the group look."""
    board = adapter.infos[0]
    adapter.settings.set_tuning("pc", Tuning(level=50))
    adapter.settings.set_tuning(board.zones[1].key, Tuning(tone=-50, level=80))
    await adapter.apply({Group.PC: Target(True, RGB(200, 100, 0), 50, base=(RGB(200, 100, 0), 100))})
    await until(lambda: 1050 in server.kinds())
    main = next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 0)
    assert main.endswith(bytes((100, 50, 0, 0)) * 2 + bytes((80, 40, 0, 0)) * 3)      # 100 % * 80 % of the half-dark colour


async def test_tuned_zone_does_not_flash_during_fade(adapter, server):
    from lumicontrol.core.synchronization import _between
    adapter.settings.openrgb_overrides = {adapter.infos[0].zones[1].key: "#0000FF"}
    dim = Target(True, RGB(200, 0, 0), 10, base=(RGB(200, 0, 0), 10))
    await adapter.apply({Group.PC: _between(dim, Target(True, RGB(0, 200, 0), 10, base=(RGB(0, 200, 0), 10)), .5)})
    await until(lambda: 1050 in server.kinds())
    main = next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 0)
    assert main.endswith(bytes((0, 0, 26, 0)) * 3)


def leds(packet):
    return [tuple(packet[i:i + 3]) for i in range(6, len(packet), 4)]


async def test_wave_differs_per_led_and_respects_tuning(adapter, server):
    zones = adapter.infos[0].zones
    adapter.settings.openrgb_overrides = {zones[0].key: "#0000FF"}
    adapter.settings.set_tuning(zones[1].key, Tuning(level=50))
    look = Target(True, RGB(255, 255, 255), 100, base=(RGB(255, 255, 255), 100), effect=Effect("wave", 5))
    await adapter.apply({Group.PC: look, Group.KEYBOARD: look})
    await until(lambda: server.kinds().count(1050) == 3)
    main = leds(next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 0))
    own, wave = main[:2], main[2:]
    assert own == [(0, 0, 255)] * 2, "a zone with its own colour stays as it is"
    assert len(set(wave)) == 3 and all(max(c) in (127, 128) for c in wave)
    assert len(set(leds(next(p[2] for p in server.packets if p[0] == 1050 and p[1] == 2)))) == 5


async def test_animation_never_sets_modes_or_saves(adapter, server):
    look = Target(True, RGB(255, 0, 0), 100, base=(RGB(255, 0, 0), 100), effect=Effect("cycle", 3))
    adapter.settings.openrgb_modes = {adapter.infos[0].key: "Static"}       # mode based, must stay still
    await adapter.apply({Group.PC: look})
    for _ in range(12):
        await adapter.animate({Group.PC: look})
        await asyncio.sleep(0.01)
    await adapter.settle()
    await until(lambda: server.kinds().count(1101) == 2)        # one switch per device
    assert 1102 not in server.kinds()
    assert not [p for p in server.packets if p[0] in (1050, 1051) and p[1] == 0]
    assert len([p for p in server.packets if p[0] == 1050 and p[1] == 1]) > 8


@pytest.fixture
async def cheap():
    server = FakeServer([cheap_keyboard()])
    settings = Settings(openrgb_port=server.port)
    adapter = OpenRGBAdapter(lambda: settings)
    adapter.infos = await adapter.connect()
    yield adapter, server
    await adapter.close()
    server.stop()


def look(effect=None, color=RGB(255, 0, 0), level=100):
    return {Group.KEYBOARD: Target(True, color, level, base=(color, level), effect=effect)}


def writes(server):
    return [p for p in server.packets if p[0] != 50]


async def test_keyboard_without_direct_mode_is_not_streamed(cheap):
    """Frames written to a keyboard's memory blink and wear it, so its own program is started once."""
    adapter, server = cheap
    assert not adapter.infos[0].caps.direct and "Direct" in adapter.infos[0].note
    await adapter.apply(look(Effect("cycle", 3), level=70))
    for _ in range(20):
        await adapter.animate(look(Effect("cycle", 3), level=70))
    await until(lambda: writes(server))
    await adapter.apply(look(Effect("cycle", 3), level=70))     # e.g. another group changed
    await adapter.settle()
    await adapter.read()
    assert [(kind, struct.unpack("i", data[4:8])[0]) for kind, _d, data in writes(server)] == [(1101, 2)]
    sent = ModeData.unpack(iter(writes(server)[0][2][8:]), 3, 2)
    assert (sent.name, sent.speed, sent.brightness) == ("Spectrum Cycle", 0, 70), "shortest time, highest speed"


async def test_dragging_writes_to_keyboard_memory_once(cheap):
    adapter, server = cheap
    for value in range(30):
        await adapter.apply(look(color=RGB(value, 0, 0)))
        await asyncio.sleep(.01)
    assert not writes(server)
    await until(lambda: 1050 in server.kinds())
    await asyncio.sleep(.1)
    assert server.kinds().count(1050) == 1 and leds(server.packets[-1][2]) == [(29, 0, 0)] * 6


async def test_full_brightness_is_sent_even_if_already_reported(cheap):
    """OpenRGB may claim full brightness for a keyboard dimmed by its own keys."""
    adapter, server = cheap
    device = adapter._keys[adapter.infos[0].key]
    assert device.active_mode == 0 and device.modes[0].brightness == 100
    for color in (RGB(255, 0, 0), RGB(0, 255, 0)):
        await adapter.apply(look(color=color))
        await adapter.settle()
    await until(lambda: server.kinds().count(1050) == 2)
    sent = [data for kind, _d, data in writes(server) if kind == 1101]
    assert len(sent) == 1, "once per connection, not with every colour"
    assert ModeData.unpack(iter(sent[0][8:]), 3, 0).brightness == 100


async def test_keyboard_program_colours(cheap, monkeypatch):
    adapter, _server = cheap
    device = adapter._keys[adapter.infos[0].key]
    monkeypatch.setattr("lumicontrol.devices.openrgb_controller.per_led_mode_of", lambda _device: None)
    sent = []
    device.set_mode = lambda mode: (sent.append((mode.name, mode.color_mode.name, [c.red for c in mode.colors or []])),
                                    setattr(device, "active_mode", mode.id))
    device.set_colors = lambda colors, fast: sent.append(("leds", colors[0].red, colors[0].blue))
    for effect in (Effect("wave", 20), Effect("breathe", 8), Effect("wave", 20, (RGB(9, 0, 0),)),
                   Effect("wave", 20, (RGB(0, 0, 7), RGB(9, 0, 0)))):
        await adapter.apply(look(effect))
        await adapter.settle()
    assert sent == [("Color Wave", "RANDOM", [255]), ("Breathing", "MODE_SPECIFIC", [255]),
                    ("Color Wave", "MODE_SPECIFIC", [9]),
                    ("Color Wave", "MODE_SPECIFIC", [0])], "more colours than it takes: the first one, never a rainbow"


async def test_unusable_or_missing_programs_fall_back(cheap):
    adapter, _server = cheap
    device = adapter._keys[adapter.infos[0].key]
    sent = []

    def set_mode(mode):
        mode.validate(3)
        sent.append(mode.name)
        device.active_mode = mode.id
    device.set_mode, device.set_colors = set_mode, lambda colors, fast: sent.append(colors[0].blue)
    cycle = Effect("cycle", 20, (RGB(0, 0, 7), RGB(9, 0, 0)))
    spectrum, wave = device.modes[2], device.modes[1]
    spectrum.colors, spectrum.colors_min, spectrum.colors_max = [RGBColor(1, 1, 1)], 1, 1       # contradicts its flags
    await adapter.apply(look(Effect("cycle", 20)))
    await adapter.settle()
    assert sent == ["Spectrum Cycle"]
    device.modes.remove(spectrum)
    wave.colors = wave.colors_min = wave.colors_max = None
    await adapter.apply(look(Effect("cycle", 20)))
    await adapter.settle()
    assert sent[1:] == ["Color Wave"], "similar movement when there is no colour cycle"
    device.modes.remove(device.modes[2])        # Breathing; what is left cannot show chosen colours
    await adapter.apply(look(cycle))
    await adapter.settle()
    assert sent[2:] == ["Custom", 7], "nothing suitable: the first colour"


async def test_all_chosen_colours_are_spread_over_the_keys(cheap):
    adapter, server = cheap
    assert adapter.infos[0].caps.per_led
    effect = Effect("cycle", 20, (RGB(200, 0, 0), RGB(0, 200, 0), RGB(0, 0, 200)))
    await adapter.apply(look(effect, level=50))
    for _ in range(10):
        await adapter.animate(look(effect, level=50))
    await adapter.settle()
    await until(lambda: 1050 in server.kinds())
    await asyncio.sleep(.1)
    assert server.kinds().count(1050) == 1, "a still picture is written once"
    shown = leds(server.packets[-1][2])
    assert shown == [(100, 0, 0), (60, 40, 0), (20, 80, 0), (0, 80, 20), (0, 40, 60), (0, 0, 100)]
    device = adapter._keys[adapter.infos[0].key]
    assert device.modes[device.active_mode].name == "Custom"
    await adapter.apply(look(Effect("cycle", 20)))       # back to a rainbow made by the keyboard
    await adapter.settle()
    assert device.modes[device.active_mode].name == "Spectrum Cycle"


async def test_chosen_colours_win_over_the_movement(cheap, monkeypatch):
    """Without single LED control the first colour is shown."""
    adapter, _server = cheap
    device = adapter._keys[adapter.infos[0].key]
    monkeypatch.setattr("lumicontrol.devices.openrgb_controller.per_led_mode_of", lambda _device: None)
    sent = []
    device.set_mode = lambda mode: (sent.append((mode.name, mode.color_mode.name, [c.blue for c in mode.colors or []])),
                                    setattr(device, "active_mode", mode.id))
    blue, red = RGB(0, 0, 7), RGB(9, 0, 0)
    for colors in ((), (blue, red), (red, blue)):
        await adapter.apply(look(Effect("cycle", 20, colors)))
        await adapter.settle()
    assert sent == [("Spectrum Cycle", "NONE", []), ("Breathing", "MODE_SPECIFIC", [7]), ("Breathing", "MODE_SPECIFIC", [0])]


def test_static_is_used_even_if_the_device_was_showing_a_rainbow():
    from lumicontrol.devices.openrgb_controller import color_mode_of
    device = make_device("Keys", DeviceType.KEYBOARD, [("Keyboard", 5)])
    del device.modes[1]
    static = device.modes[1]
    static.flags |= ModeFlags.HAS_RANDOM_COLOR
    static.color_mode = ModeColors.RANDOM
    assert color_mode_of(device) is static and static.color_mode is ModeColors.MODE_SPECIFIC


def test_program_names():
    from lumicontrol.core.effects import programs_for
    names = ["Custom", "Static", "Respire", "Rainbow", "Reactive Wave", "Stars Twinkle", "Rainbow Wheel", "Sine Wave"]
    assert programs_for("cycle", names)[0] == "Sine Wave" and "Reactive Wave" not in programs_for("wave", names)
    assert programs_for("breathe", names) == ["Respire"] and programs_for("twinkle", names)[0] == "Stars Twinkle"
    assert programs_for("wave", ["Color Wave long", "Color Wave short", "Rainbow Wave"])[0] == "Rainbow Wave"
    assert programs_for("cycle", ["Custom", "Static"]) == []


async def test_last_change_is_written_on_close_and_dark_stays_dark(cheap):
    adapter, server = cheap
    await adapter.apply(look(Effect("wave", 20)))
    await adapter.settle()
    await adapter.apply({Group.KEYBOARD: Target(False, RGB(255, 0, 0), 100, effect=Effect("wave", 20))})
    await adapter.close()
    await until(lambda: 1050 in server.kinds())
    assert leds(server.packets[-1][2]) == [(0, 0, 0)] * 6


async def test_slow_openrgb_does_not_build_up_a_queue(adapter, server):
    server.delay = 0.01
    look = Target(True, RGB(255, 0, 0), 100, base=(RGB(255, 0, 0), 100), effect=Effect("wave", 3))
    await adapter.apply({Group.PC: look})
    for _ in range(20):
        await adapter.animate({Group.PC: look})
    server.packets.clear()
    started = time.monotonic()
    await adapter.apply({Group.PC: Target(False, RGB(0, 0, 0), 0)})
    await until(lambda: any(not any(p[2][6:]) for p in server.packets if p[0] == 1050 and p[1] == 1))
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
    await until(lambda: 1050 in server.kinds())
    server.stop()
    await until(lambda: status() is Connection.DISCONNECTED, 6)
    again = FakeServer([board()], server.port)
    await until(lambda: 1050 in again.kinds(), 8)      # colour returns by itself
    assert status() is Connection.CONNECTED
    await manager.stop()
    again.stop()
