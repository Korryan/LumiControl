import asyncio
import json
from datetime import datetime

import pytest
from conftest import until

from lumicontrol.core.color import RGB, WHITE, hsv_to_rgb
from lumicontrol.core.lighting_manager import due_profile
from lumicontrol.core.lighting_state import Connection, Group, Tuning

RED, BLUE = RGB(255, 0, 0), RGB(0, 0, 255)


def adapter(manager, group):
    return next(r.adapter for r in manager.runtimes if group in r.adapter.groups)


def shown(manager, group):
    return adapter(manager, group).state[group]


async def settle(manager):
    await asyncio.sleep(0)
    await asyncio.wait_for(asyncio.gather(*(r.flush() for r in manager.runtimes)), 3)


async def test_first_run_changes_nothing(manager):
    await asyncio.sleep(0.1)
    assert all(not r.adapter.applied for r in manager.runtimes)


async def test_global_color_reaches_only_linked(manager):
    manager.set_linked(Group.TAPO, False)
    manager.set_global_color(RED)
    await settle(manager)
    assert shown(manager, Group.PC).color == RED
    assert manager.groups[Group.TAPO].color == WHITE
    assert shown(manager, Group.TAPO).color == WHITE


async def test_global_brightness_preserves_individual_colors(manager):
    manager.set_group(Group.PC, color=RED)
    manager.set_group(Group.TAPO, color=BLUE)
    manager.set_global_brightness(40)
    await settle(manager)
    assert (shown(manager, Group.PC).color, shown(manager, Group.PC).brightness) == (RED, 40)
    assert (shown(manager, Group.TAPO).color, shown(manager, Group.TAPO).brightness) == (BLUE, 40)


async def test_independent_control(manager):
    manager.set_group(Group.MOUSE, color=RED, brightness=10)
    await settle(manager)
    assert shown(manager, Group.MOUSE).brightness == 10
    assert manager.groups[Group.KEYBOARD].color == WHITE


async def test_relinking_adopts_global(manager):
    manager.set_linked(Group.PC, False)
    manager.set_global_color(BLUE)
    manager.set_linked(Group.PC, True)
    await settle(manager)
    assert shown(manager, Group.PC).color == BLUE


async def test_off_and_on_restores_color_and_brightness(manager):
    manager.set_group(Group.PC, color=RED, brightness=33)
    manager.set_all_power(False)
    await settle(manager)
    assert not shown(manager, Group.PC).power
    manager.set_all_power(True)
    await settle(manager)
    assert (shown(manager, Group.PC).color, shown(manager, Group.PC).brightness) == (RED, 33)


async def test_brightness_never_accumulates(manager):
    manager.set_global_color(RGB(200, 100, 50))
    for value in (50, 10, 50, 1, 50):
        manager.set_global_brightness(value)
        await settle(manager)
    assert manager.target(Group.PC).scaled == RGB(100, 50, 25)
    assert manager.groups[Group.PC].color == RGB(200, 100, 50)


async def test_calibration_is_applied(manager):
    manager.settings.set_tuning("pc", Tuning(level=70))
    manager.set_global_brightness(100)
    await settle(manager)
    assert shown(manager, Group.PC).brightness == 70
    assert shown(manager, Group.TAPO).brightness == 100


async def test_tone_keeps_shared_color(manager):
    """Devices share a colour, but each one is lightened or darkened on its own."""
    manager.settings.set_tuning("pc", Tuning(tone=-50))
    manager.settings.set_tuning("keyboard", Tuning(tone=50, level=40))
    manager.set_global_color(RED)
    manager.set_global_brightness(100)
    await settle(manager)
    assert shown(manager, Group.PC).color == RGB(128, 0, 0)
    assert shown(manager, Group.KEYBOARD).color == RGB(255, 128, 128) and shown(manager, Group.KEYBOARD).brightness == 40
    assert shown(manager, Group.MOUSE).color == RED
    assert all(state.color == RED and state.brightness == 100 for state in manager.groups.values())


@pytest.mark.parametrize("tone", [-60, 0, 50])
async def test_tuned_strip_is_read_back_without_drift(manager, monkeypatch, tone):
    from lumicontrol.core import lighting_manager
    from lumicontrol.core.color import rgb_to_hsv
    monkeypatch.setattr(lighting_manager, "EXTERNAL_GRACE", 0)
    manager.settings.set_tuning("tapo", Tuning(tone=tone, level=50))
    manager.set_global_color(RGB(255, 120, 20))
    manager.set_global_brightness(80)
    await settle(manager)
    strip = adapter(manager, Group.TAPO)

    def report(brightness, color=None):     # a real strip reports full-value colour and separate brightness
        target = manager.target(Group.TAPO)
        hue, sat, value = rgb_to_hsv(color or target.color)
        strip.external_change(Group.TAPO, hsv_to_rgb(hue, sat), max(1, round(brightness(target) * value / 100)))
    report(lambda t: t.brightness)
    await asyncio.sleep(0.1)
    assert (manager.groups[Group.TAPO].color, manager.groups[Group.TAPO].brightness) == (RGB(255, 120, 20), 80)
    report(lambda t: t.brightness / 2)      # dimmed to a half in the mobile app
    await until(lambda: abs(manager.groups[Group.TAPO].brightness - 40) <= 2)
    assert manager.groups[Group.TAPO].color == RGB(255, 120, 20)


async def test_dragging_is_coalesced_and_last_value_wins(manager):
    for value in range(1, 101):
        manager.set_global_brightness(value)
        if value % 10 == 0:
            await asyncio.sleep(0.002)
    manager.set_global_brightness(57)
    await settle(manager)
    pc = adapter(manager, Group.PC)
    assert pc.applied[-1][Group.PC].brightness == 57
    assert len(pc.applied) < 20


async def test_one_failure_does_not_stop_others(manager):
    adapter(manager, Group.TAPO).failing = True
    manager.set_global_color(RED)
    await until(lambda: shown(manager, Group.PC).color == RED)
    await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.DISCONNECTED)
    assert manager.snapshot().status[Group.PC].connection is Connection.CONNECTED


async def test_latest_command_is_applied_after_reconnect(manager):
    tapo = adapter(manager, Group.TAPO)
    tapo.failing = True
    manager.set_global_color(RED)
    await until(lambda: manager.snapshot().status[Group.TAPO].connection is Connection.DISCONNECTED)
    manager.set_global_color(BLUE)
    tapo.failing = False
    await until(lambda: shown(manager, Group.TAPO).color == BLUE)


async def test_pc_is_reapplied_after_reconnect(manager):
    manager.set_global_color(RED)
    await settle(manager)
    pc = adapter(manager, Group.PC)
    pc.failing = True
    await until(lambda: manager.snapshot().status[Group.PC].connection is Connection.DISCONNECTED)
    pc.external_change(Group.PC, WHITE, 100)       # device lost its state
    pc.failing = False
    await until(lambda: shown(manager, Group.PC).color == RED)


async def test_external_tapo_change_is_adopted_not_overwritten(manager):
    tapo = adapter(manager, Group.TAPO)
    before = len(tapo.applied)
    tapo.external_change(Group.TAPO, BLUE, 25)
    await until(lambda: manager.groups[Group.TAPO].color == BLUE)
    assert manager.groups[Group.TAPO].brightness == 25
    assert len(tapo.applied) == before
    tapo.external_change(Group.TAPO, BLUE, 25, power=False)
    await until(lambda: not manager.groups[Group.TAPO].power)
    assert manager.groups[Group.TAPO].color == BLUE


async def test_profile_activation(manager):
    manager.activate_profile("movie")
    await settle(manager)
    assert not shown(manager, Group.PC).power
    assert shown(manager, Group.TAPO).brightness == 10
    assert manager.active_profile == "movie"
    manager.set_global_brightness(50)
    assert manager.active_profile is None and manager.last_profile == "movie"


async def test_transition_ends_on_exact_target(manager):
    manager.settings.transition_ms = 120
    manager.activate_profile("day")
    await settle(manager)
    manager.activate_profile("gaming")
    await settle(manager)
    pc = adapter(manager, Group.PC)
    assert pc.applied[-1][Group.PC] == manager.target(Group.PC)


async def test_blackout_keeps_intended_state(manager, tmp_path):
    manager.set_global_color(RED)
    await settle(manager)
    await manager.blackout_and_flush("shutdown")
    assert not shown(manager, Group.PC).power and not shown(manager, Group.TAPO).power
    saved = json.loads((tmp_path / "state.json").read_text("utf-8"))
    assert saved["groups"]["pc"] == {"power": True, "color": "#FF0000", "brightness": 100, "linked": True}
    manager.end_blackout("shutdown", True)
    await settle(manager)
    assert shown(manager, Group.PC).color == RED


async def test_blackout_without_restore_stays_dark(manager):
    manager.set_global_color(RED)
    manager.start_blackout("lock")
    manager.end_blackout("lock", False)
    await settle(manager)
    assert not shown(manager, Group.PC).power
    assert manager.groups[Group.PC].color == RED


async def restart(make_manager, prepare):
    first = make_manager()
    first.start()
    first.activate_profile("evening")
    await settle(first)
    await first.stop()
    second = make_manager(prepare)
    second.start()
    return second


async def test_startup_restores_pc_and_keeps_tapo(make_manager):
    manager = await restart(make_manager, None)
    await until(lambda: shown(manager, Group.PC).brightness == 20)
    await asyncio.sleep(0.05)
    assert not adapter(manager, Group.TAPO).applied
    assert Group.PC in manager.timeline
    assert manager.last_profile == "evening"
    await manager.stop()


async def test_startup_policies_are_independent(make_manager):
    def prepare(settings):
        settings.startup_policy = {"pc": "off", "keyboard": "profile", "mouse": "keep", "tapo": "profile"}
        settings.startup_profile = {"keyboard": "gaming", "tapo": "movie"}
    manager = await restart(make_manager, prepare)
    await until(lambda: shown(manager, Group.KEYBOARD).brightness == 70 and shown(manager, Group.TAPO).brightness == 10)
    await until(lambda: not shown(manager, Group.PC).power)
    assert not adapter(manager, Group.MOUSE).applied
    await manager.stop()


async def test_pc_does_not_wait_for_tapo(make_manager):
    manager = await restart(make_manager, lambda s: s.startup_policy.update(tapo="last"))
    adapter(manager, Group.TAPO).failing = True
    await until(lambda: shown(manager, Group.PC).brightness == 20)
    assert shown(manager, Group.TAPO).brightness == 100
    adapter(manager, Group.TAPO).failing = False
    await until(lambda: shown(manager, Group.TAPO).brightness == 40)
    await manager.stop()


async def test_hardware_save_only_for_capable_devices(manager):
    pc = adapter(manager, Group.PC)
    manager.set_global_brightness(20)
    await settle(manager)
    assert not pc.saved, "sliders must never write to device memory"
    await manager.save_to_hardware("mock-board")
    assert pc.saved[0][0] == "mock-board" and pc.saved[0][1].brightness == 20
    try:
        await manager.save_to_hardware("mock-ram")
        raise AssertionError("save must be refused")
    except Exception as error:
        assert "nehlásí podporu" in str(error)


def test_schedule_crossing():
    rules = [{"time": "07:00", "profile": "a"}, {"time": "20:00", "profile": "b"}]
    day = datetime(2026, 5, 5)
    at = lambda h, m: day.replace(hour=h, minute=m)
    assert due_profile(rules, at(19, 59), at(20, 0)) == "b"
    assert due_profile(rules, at(20, 0), at(20, 1)) is None
    assert due_profile(rules, at(6, 0), at(21, 0)) == "b"
    assert due_profile(rules, day.replace(day=4, hour=19), at(1, 0)) == "b"
