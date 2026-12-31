"""Animated effects. Pure functions of time, so every device stays in step."""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache

from .color import RGB, hsv_to_rgb, mix, parse_hex, scale

CYCLE, WAVE, BREATHE, TWINKLE = "cycle", "wave", "breathe", "twinkle"
DEFAULT_SECONDS = {CYCLE: 120, WAVE: 20, BREATHE: 8, TWINKLE: 6}
MIN_SECONDS, MAX_SECONDS, MAX_COLORS = 3, 600, 6     # the lower limit also rules out strobing
# Names OpenRGB uses for programs that run inside a device, best match first.
PROGRAMS = {
    CYCLE: ("spectrum cycle", "color cycle", "colour cycle", "spectrum", "neon", "cycle"),
    WAVE: ("rainbow wave", "color wave", "colour wave", "wave", "rainbow", "waterfall", "wheel"),
    BREATHE: ("breath", "respire", "pulse"),
    TWINKLE: ("starlight", "twinkle", "stars", "raindrop"),
}
SIMILAR = {CYCLE: WAVE, WAVE: CYCLE, TWINKLE: BREATHE}      # moving in another way is better than standing still
STEPS = 1536        # one step is at most one 8-bit level of a rainbow


@dataclass(frozen=True)
class Effect:
    """``colors`` are used by cycle and wave (empty: rainbow), the others use the colour of the light."""

    kind: str
    seconds: int = 60
    colors: tuple[RGB, ...] = ()

    @property
    def own_colors(self) -> bool:
        return self.kind in (CYCLE, WAVE)

    def shown_colors(self, base: RGB) -> tuple[RGB, ...]:
        """Colours that represent the effect in the interface."""
        if not self.own_colors:
            return (base,)
        return self.colors or tuple(hsv_to_rgb(hue, 100) for hue in range(0, 360, 60))

    def spread_at(self, position: float) -> RGB:
        """Still picture of all chosen colours, blended from the first (0) to the last (1)."""
        index, part = divmod(min(max(position, 0.0), 1.0) * (len(self.colors) - 1), 1)
        return mix(self.colors[int(index)], self.colors[min(int(index) + 1, len(self.colors) - 1)], part)

    @property
    def pace(self) -> float:
        """0 is the slowest, 1 the fastest; logarithmic."""
        return math.log(MAX_SECONDS / self.seconds) / math.log(MAX_SECONDS / MIN_SECONDS)

    @property
    def frame_interval(self) -> float:
        """Slow effects need fewer frames to look smooth."""
        return min(0.25, self.seconds / 700)

    def color_at(self, now: float, position: float | None, base: RGB) -> RGB:
        """Colour at a time; ``position`` is 0..1 along the zone, None for a light with one colour."""
        phase = now / self.seconds
        if self.kind == CYCLE:
            return palette(self.colors)[int(phase * STEPS) % STEPS]
        if self.kind == WAVE:
            return palette(self.colors)[int((phase - (position or 0)) * STEPS) % STEPS]
        if self.kind == TWINKLE and position is not None:
            offset = math.sin(position * 12345.678) * 1000       # stable pseudo-random phase of each LED
            pulse = max(0.0, math.sin(2 * math.pi * (phase + offset))) ** 3
            return scale(base, 20 + 80 * pulse)
        return scale(base, 12 + 88 * (0.5 - 0.5 * math.cos(2 * math.pi * phase)))

    def to_dict(self) -> dict:
        return {"kind": self.kind, "seconds": self.seconds, "colors": [c.hex for c in self.colors]}

    @classmethod
    def from_dict(cls, raw: object) -> "Effect | None":
        """Build from untrusted JSON; None when anything is invalid."""
        if not isinstance(raw, dict) or raw.get("kind") not in DEFAULT_SECONDS:
            return None
        seconds, colors = raw.get("seconds"), raw.get("colors", [])
        if not isinstance(seconds, int) or isinstance(seconds, bool) or not MIN_SECONDS <= seconds <= MAX_SECONDS:
            return None
        if not isinstance(colors, list) or len(colors) > MAX_COLORS:
            return None
        try:
            return cls(raw["kind"], seconds, tuple(parse_hex(c) for c in colors))
        except ValueError:
            return None


def programs_for(kind: str, names: Iterable[str]) -> list[str]:
    """Built-in modes that resemble an effect, best first. Modes reacting to typing are left out."""
    usable = [n for n in names if "react" not in n.lower() and "music" not in n.lower()]
    result: list[str] = []
    for words in (PROGRAMS[kind], PROGRAMS.get(SIMILAR.get(kind, ""), ())):
        for word in words:
            result += [n for n in sorted(usable, key=len) if word in n.lower() and n not in result]
    return result


def pick_programs(effect: Effect, room: Mapping[str, int]) -> list[str]:
    """Built-in modes to try for an effect, best first; ``room`` says how many colours each mode takes.

    The chosen colours matter more than the movement: a program that cannot
    show them all gets the first ones, and a rainbow only runs when asked for.
    """
    names = programs_for(effect.kind, room)
    if effect.own_colors and not effect.colors:
        return names
    wanted = len(effect.colors) if effect.own_colors else 1
    breathing = [n for n in programs_for(BREATHE, room) if n not in names]
    every = names + breathing
    # One colour cannot cycle, so a keyboard that lacks room for all of them breathes instead.
    partly = breathing + names if effect.kind == CYCLE else every
    return ([n for n in every if room[n] >= wanted]
            + sorted((n for n in partly if 0 < room[n] < wanted), key=lambda n: -room[n]))


def needs_spread(effect: Effect, room: Mapping[str, int]) -> bool:
    """No built-in mode shows all chosen colours, so a device with single LEDs should show them side by side."""
    if not effect.own_colors or len(effect.colors) < 2:
        return False
    return not any(room[name] >= len(effect.colors) for name in pick_programs(effect, room))


@lru_cache(maxsize=16)
def palette(colors: tuple[RGB, ...]) -> tuple[RGB, ...]:
    """Closed loop through the colours, a rainbow when there are none."""
    if not colors:
        return tuple(hsv_to_rgb(i * 360 / STEPS, 100) for i in range(STEPS))
    result = []
    for step in range(STEPS):
        index, part = divmod(step * len(colors) / STEPS, 1)
        result.append(mix(colors[int(index)], colors[(int(index) + 1) % len(colors)], part))
    return tuple(result)
