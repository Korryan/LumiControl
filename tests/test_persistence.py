import json
from dataclasses import replace

import pytest

from lumicontrol.core.color import RGB
from lumicontrol.core.lighting_state import Group, GroupState
from lumicontrol.core.profile_manager import Profile, ProfileManager
from lumicontrol.core.settings_manager import Settings, SettingsManager, valid_host


def test_settings_round_trip(tmp_path):
    manager = SettingsManager(tmp_path)
    manager.settings.theme = "light"
    manager.settings.tapo_host = "192.168.1.20"
    manager.settings.schedule = [{"time": "20:00", "profile": "x"}]
    manager.save()
    assert SettingsManager(tmp_path).settings == manager.settings


def test_invalid_settings_fall_back():
    settings = Settings.from_dict({
        "theme": "pink", "openrgb_port": 99999, "openrgb_host": "8.8.8.8", "tapo_poll_seconds": 0, "autostart": "yes",
        "calibration": {"pc": 500, "tapo": 50, "evil": 1}, "startup_policy": {"pc": "explode", "tapo": "off"},
        "schedule": [{"time": "25:00", "profile": "a"}, {"time": "06:30", "profile": "b"}, 5],
        "favorites": ["#FF0000", "nope", 3], "unknown": 1, "tapo_connection": {"credentials": "x", "https": True}})
    assert settings.theme == "dark" and settings.openrgb_port == 6742 and settings.openrgb_host == "127.0.0.1"
    assert settings.tapo_poll_seconds == 20 and settings.autostart is False
    # the brightness multiplier of version 1.0 is carried over
    assert settings.tuning == {"pc": {"tone": 0, "level": 100}, "tapo": {"tone": 0, "level": 50}}
    bad = Settings.from_dict({"tuning": {"a": {"tone": 500, "level": 0}, "b": 3, "c": {"tone": -20, "level": 40}}})
    assert bad.tuning == {"a": {"tone": 0, "level": 100}, "c": {"tone": -20, "level": 40}}
    assert settings.startup_policy["pc"] == "last" and settings.startup_policy["tapo"] == "off"
    assert settings.schedule == [{"time": "06:30", "profile": "b"}]
    assert settings.favorites == ["#FF0000"]
    assert settings.tapo_connection == {"https": True}


@pytest.mark.parametrize("raw", [None, [], "x", 5])
def test_settings_of_wrong_type(raw):
    assert Settings.from_dict(raw) == Settings()


def test_automatic_behaviour_is_off_by_default():
    settings = Settings()
    assert not any((settings.autostart, settings.off_on_lock, settings.off_on_shutdown, settings.off_on_sleep,
                    settings.schedule_enabled, settings.restore_after_wake, settings.openrgb_autostart, settings.hotkeys))
    assert settings.startup_policy["tapo"] == "keep"


def test_damaged_file_is_kept_aside(tmp_path):
    (tmp_path / "settings.json").write_text("{broken", "utf-8")
    assert SettingsManager(tmp_path).settings == Settings()
    assert (tmp_path / "settings.bad").exists()


@pytest.mark.parametrize("host, ok", [("192.168.1.5", True), ("10.0.0.1", True), ("127.0.0.1", True), ("pasek.local", True),
                                      ("8.8.8.8", False), ("1.2.3", False), ("", False), ("a b", False), ("http://x", False)])
def test_host_validation(host, ok):
    assert valid_host(host) is ok


def test_default_profiles(tmp_path):
    profiles = {p.name: p for p in ProfileManager(tmp_path).profiles}
    assert list(profiles) == ["Vypnuto", "Normální", "Vlastní", "Denní", "Večerní", "Herní", "Film", "Noční"]
    assert profiles["Denní"].groups[Group.PC].brightness == 80
    assert profiles["Večerní"].groups[Group.TAPO].brightness == 40
    assert not profiles["Film"].groups[Group.PC].power
    assert not any(s.power for s in profiles["Noční"].groups.values())
    assert not any(s.power for s in profiles["Vypnuto"].groups.values())
    assert all(s.effect.kind == "cycle" and s.effect.seconds >= 60 for s in profiles["Normální"].groups.values())


def test_new_builtin_profiles_are_added_once(tmp_path):
    """Files written by version 1.1 have no marker; a later deletion must be respected."""
    manager = ProfileManager(tmp_path)
    manager.save()
    raw = json.loads(manager.path.read_text("utf-8"))
    del raw["starter"]
    raw["profiles"] = [p for p in raw["profiles"] if p["id"] not in ("off", "normal", "custom")]
    manager.path.write_text(json.dumps(raw), "utf-8")
    manager = ProfileManager(tmp_path)
    assert [p.id for p in manager.profiles][:4] == ["off", "normal", "custom", "day"]
    manager.delete("normal")
    assert "normal" not in [p.id for p in ProfileManager(tmp_path).profiles]


def test_profile_editing_persists(tmp_path):
    manager = ProfileManager(tmp_path)
    manager.upsert(Profile("Test", "star", RGB(1, 2, 3), {Group.PC: GroupState(True, RGB(9, 8, 7), 42, False)}))
    manager.move(manager.profiles[-1].id, -20)
    manager.delete("day")
    loaded = ProfileManager(tmp_path).profiles
    assert [p.name for p in loaded] == ["Test", "Vypnuto", "Normální", "Vlastní", "Večerní", "Herní", "Film", "Noční"]
    assert loaded[0].groups[Group.PC] == GroupState(True, RGB(9, 8, 7), 42, False)


def test_export_import(tmp_path):
    manager = ProfileManager(tmp_path)
    manager.upsert(replace(manager.get("custom"), overrides={"Board|SERIAL123|1/0": "#FF0000"}))
    assert ProfileManager(tmp_path).get("custom").overrides == {"Board|SERIAL123|1/0": "#FF0000"}
    target = tmp_path / "export.json"
    manager.export_to(target)
    assert set(json.loads(target.read_text("utf-8"))) == {"format", "version", "profiles"}
    assert "SERIAL123" not in target.read_text("utf-8")
    assert manager.import_from(target) == 8
    assert len({p.id for p in manager.profiles}) == 16
    assert manager.profiles[9].groups == manager.get("normal").groups       # effects survive


@pytest.mark.parametrize("groups", [{"pc": {"brightness": 200}}, {"pc": {"power": "yes"}}, {"pc": {"color": "blue"}}, {"pc": 1}, None,
                                    {"pc": {"effect": {"kind": "strobe", "seconds": 5}}},
                                    {"pc": {"effect": {"kind": "cycle", "seconds": 0}}}])
def test_import_rejects_invalid_profiles(tmp_path, groups):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"format": "lumicontrol-profiles", "version": 1,
                                "profiles": [{"name": "x", "groups": groups}]}), "utf-8")
    manager = ProfileManager(tmp_path)
    with pytest.raises(ValueError):
        manager.import_from(path)
    assert len(manager.profiles) == 8


@pytest.mark.parametrize("text", ["", "[]", "{}", "\x00", '{"format": "other"}'])
def test_import_rejects_foreign_files(tmp_path, text):
    path = tmp_path / "bad.json"
    path.write_text(text, "utf-8")
    with pytest.raises(ValueError):
        ProfileManager(tmp_path).import_from(path)
