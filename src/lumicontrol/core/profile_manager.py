"""Lighting profiles: create, edit, reorder, import and export."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from .color import RGB, WHITE, parse_hex
from .effects import CYCLE, Effect
from .lighting_state import Group, GroupState
from .storage import load_or_none, read_json, write_json

FORMAT = "lumicontrol-profiles"
VERSION = 1
MAX_PROFILES = 100
STARTER_SET = 2      # raised when new built-in profiles are added to existing installations
PROFILE_ICONS = ("sun", "sunset", "gamepad", "film", "moon", "star", "bulb", "desktop", "heart", "book", "power", "colors")

WARM_WHITE = RGB(255, 180, 107)
WARM_ORANGE = RGB(255, 120, 20)
PURPLE = RGB(140, 40, 255)
BLUE = RGB(0, 80, 255)


@dataclass
class Profile:
    name: str
    icon: str = "star"
    accent: RGB = WHITE
    groups: dict[Group, GroupState] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    overrides: dict[str, str] | None = None     # colours of single devices and zones; None leaves them alone

    def to_dict(self, private: bool = True) -> dict:
        result = {"id": self.id, "name": self.name, "icon": self.icon, "accent": self.accent.hex,
                  "groups": {g.value: s.to_dict() for g, s in self.groups.items()}}
        if private and self.overrides is not None:      # keys may contain serial numbers
            result["overrides"] = self.overrides
        return result

    @classmethod
    def from_dict(cls, raw: object) -> "Profile":
        """Strictly validate one profile; unknown keys are ignored."""
        if not isinstance(raw, dict):
            raise ValueError("Profil musí být objekt.")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Profil nemá platný název.")
        groups_raw = raw.get("groups")
        if not isinstance(groups_raw, dict):
            raise ValueError("Profil neobsahuje nastavení zařízení.")
        groups: dict[Group, GroupState] = {}
        for group in Group:
            if group.value in groups_raw:
                item = groups_raw[group.value]
                if not isinstance(item, dict):
                    raise ValueError("Neplatné nastavení zařízení v profilu.")
                state = GroupState.from_dict(item)
                for key in ("power", "brightness", "linked"):
                    if key in item and getattr(state, key) != item[key]:
                        raise ValueError(f"Neplatná hodnota „{key}“ v profilu {name[:40]}.")
                if item.get("effect") is not None and state.effect is None:
                    raise ValueError(f"Neplatný efekt v profilu {name[:40]}.")
                if "color" in item:
                    try:
                        parse_hex(item["color"])
                    except ValueError:
                        raise ValueError(f"Neplatná barva v profilu {name[:40]}.") from None
                groups[group] = state
        icon = raw.get("icon") if raw.get("icon") in PROFILE_ICONS else "star"
        try:
            accent = parse_hex(raw.get("accent", ""))
        except ValueError:
            accent = WHITE
        profile_id = raw.get("id")
        if not isinstance(profile_id, str) or not 1 <= len(profile_id) <= 64:
            profile_id = uuid.uuid4().hex
        overrides = raw.get("overrides")
        if isinstance(overrides, dict):
            overrides = {k: v for k, v in list(overrides.items())[:500] if isinstance(k, str) and _is_hex(v)}
        else:
            overrides = None
        return cls(name.strip()[:40], icon, accent, groups, profile_id, overrides)


def _is_hex(value: object) -> bool:
    try:
        parse_hex(value)  # type: ignore[arg-type]
        return True
    except ValueError:
        return False


def starter_profiles() -> list[Profile]:
    """The three everyday profiles: off, slowly changing colours and the user's own."""
    def everywhere(state: GroupState) -> dict[Group, GroupState]:
        return {g: replace(state) for g in Group}
    return [
        Profile("Vypnuto", "power", RGB(150, 155, 165), everywhere(GroupState(False)), "off"),
        Profile("Normální", "colors", RGB(0, 190, 200), everywhere(GroupState(True, WHITE, 70, True, Effect(CYCLE, 180))),
                "normal", {}),
        Profile("Vlastní", "star", WARM_WHITE, everywhere(GroupState(True, WARM_WHITE, 60)), "custom", {}),
    ]


def default_profiles() -> list[Profile]:
    def build(pid: str, name: str, icon: str, accent: RGB, pc: GroupState, tapo: GroupState) -> Profile:
        return Profile(name, icon, accent, {
            Group.PC: pc, Group.KEYBOARD: replace(pc), Group.MOUSE: replace(pc), Group.TAPO: tapo}, pid, {})

    on = GroupState
    return [
        *starter_profiles(),
        build("day", "Denní", "sun", WHITE, on(True, WHITE, 80), on(True, WHITE, 100)),
        build("evening", "Večerní", "sunset", WARM_ORANGE, on(True, WARM_ORANGE, 20), on(True, WARM_ORANGE, 40)),
        build("gaming", "Herní", "gamepad", PURPLE, on(True, PURPLE, 70), on(True, BLUE, 60)),
        build("movie", "Film", "film", WARM_WHITE, on(False, WARM_WHITE, 10), on(True, WARM_WHITE, 10)),
        build("night", "Noční", "moon", RGB(96, 112, 160), on(False, WARM_ORANGE, 10), on(False, WARM_ORANGE, 10)),
    ]


class ProfileManager:
    def __init__(self, folder: Path) -> None:
        self.path = folder / "profiles.json"
        raw = load_or_none(self.path)
        try:
            self.profiles = self._parse(raw) if raw is not None else default_profiles()
            if raw is not None and raw.get("starter") != STARTER_SET:       # type: ignore[union-attr]
                known = {p.id for p in self.profiles}
                self.profiles[:0] = [p for p in starter_profiles() if p.id not in known]
        except ValueError:
            self.profiles = default_profiles()

    @staticmethod
    def _parse(raw: object) -> list[Profile]:
        if not isinstance(raw, dict) or raw.get("format") != FORMAT:
            raise ValueError("Soubor není export profilů LumiControl.")
        if raw.get("version") != VERSION:
            raise ValueError("Nepodporovaná verze souboru s profily.")
        items = raw.get("profiles")
        if not isinstance(items, list) or len(items) > MAX_PROFILES:
            raise ValueError("Soubor obsahuje neplatný seznam profilů.")
        return [Profile.from_dict(item) for item in items]

    @staticmethod
    def _payload(profiles: list[Profile], private: bool) -> dict:
        return {"format": FORMAT, "version": VERSION, "profiles": [p.to_dict(private) for p in profiles]}

    def save(self) -> None:
        write_json(self.path, {**self._payload(self.profiles, True), "starter": STARTER_SET})

    def get(self, profile_id: str | None) -> Profile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)

    def upsert(self, profile: Profile) -> None:
        for index, existing in enumerate(self.profiles):
            if existing.id == profile.id:
                self.profiles[index] = profile
                break
        else:
            if len(self.profiles) >= MAX_PROFILES:
                raise ValueError("Byl dosažen maximální počet profilů.")
            self.profiles.append(profile)
        self.save()

    def delete(self, profile_id: str) -> None:
        self.profiles = [p for p in self.profiles if p.id != profile_id]
        self.save()

    def move(self, profile_id: str, offset: int) -> None:
        index = next(i for i, p in enumerate(self.profiles) if p.id == profile_id)
        target = min(max(index + offset, 0), len(self.profiles) - 1)
        self.profiles.insert(target, self.profiles.pop(index))
        self.save()

    def export_to(self, path: Path) -> None:
        """Only lighting values: no credentials, addresses or device identifiers."""
        write_json(path, self._payload(self.profiles, False))

    def import_from(self, path: Path) -> int:
        """Add profiles from a file as new entries; nothing is overwritten."""
        imported = self._parse(read_json(path))
        if len(self.profiles) + len(imported) > MAX_PROFILES:
            raise ValueError("Byl by překročen maximální počet profilů.")
        for profile in imported:
            profile.id = uuid.uuid4().hex
        self.profiles.extend(imported)
        self.save()
        return len(imported)
