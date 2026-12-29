"""RGB/HSV colour maths. All functions are pure."""
from __future__ import annotations

import colorsys
import re
from typing import NamedTuple

_HEX = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


class RGB(NamedTuple):
    """An 8-bit RGB colour."""

    r: int
    g: int
    b: int

    @property
    def hex(self) -> str:
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"


BLACK = RGB(0, 0, 0)
WHITE = RGB(255, 255, 255)


def parse_hex(text: str) -> RGB:
    """Parse ``#RRGGBB``, ``RRGGBB`` or the short ``#RGB`` form."""
    match = _HEX.match(text.strip()) if isinstance(text, str) else None
    if not match:
        raise ValueError("Invalid HEX colour")
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return RGB(int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))


def rgb_to_hsv(color: RGB) -> tuple[float, float, float]:
    """Return hue 0-360, saturation 0-100, value 0-100."""
    h, s, v = colorsys.rgb_to_hsv(color.r / 255, color.g / 255, color.b / 255)
    return h * 360, s * 100, v * 100


def hsv_to_rgb(hue: float, saturation: float, value: float = 100) -> RGB:
    """Convert hue 0-360 (wraps), saturation 0-100, value 0-100 to RGB."""
    s = min(max(saturation, 0), 100) / 100
    v = min(max(value, 0), 100) / 100
    r, g, b = colorsys.hsv_to_rgb((hue % 360) / 360, s, v)
    return RGB(round(r * 255), round(g * 255), round(b * 255))


def scale(color: RGB, percent: float) -> RGB:
    """Scale a *base* colour by brightness.

    Callers must always pass the original base colour; scaling an already
    scaled colour would lose precision and drift towards black.
    """
    factor = min(max(percent, 0), 100) / 100
    return RGB(*(round(channel * factor) for channel in color))


def toned(color: RGB, tone: int) -> RGB:
    """Move a colour towards black (negative tone) or white (positive), in percent."""
    return scale(color, 100 + tone) if tone < 0 else mix(color, WHITE, tone / 100)


def untoned(color: RGB, tone: int) -> RGB:
    """Base colour for a full-value colour read back from a device tuned by ``tone``.

    Only the white side changes hue-independent saturation; the black side is
    reported by devices as brightness.
    """
    if tone <= 0:
        return color
    hue, saturation, value = rgb_to_hsv(color)
    return hsv_to_rgb(hue, min(100, saturation / (1 - min(tone, 99) / 100)), value)


def calibrated(brightness: int, multiplier: int) -> int:
    """Apply a per-device multiplier (percent) to a brightness (percent).

    A lit device never becomes dark just because of rounding.
    """
    if brightness <= 0:
        return 0
    return min(100, max(1, round(brightness * multiplier / 100)))


def uncalibrated(brightness: int, multiplier: float) -> int:
    """Inverse of :func:`calibrated`, used when reading a device back."""
    if brightness <= 0:
        return 0
    return min(100, max(1, round(brightness * 100 / max(1, multiplier))))


def mix(start: RGB, end: RGB, t: float) -> RGB:
    """Linear interpolation used for optional smooth transitions."""
    return RGB(*(round(a + (b - a) * t) for a, b in zip(start, end)))


def kelvin_to_rgb(kelvin: int) -> RGB:
    """Rough display approximation of a colour temperature."""
    points = [(2000, RGB(255, 137, 14)), (2700, RGB(255, 169, 87)), (4000, RGB(255, 209, 163)),
              (5000, RGB(255, 228, 206)), (6500, WHITE)]
    if kelvin <= points[0][0]:
        return points[0][1]
    for (k0, c0), (k1, c1) in zip(points, points[1:]):
        if kelvin <= k1:
            return mix(c0, c1, (kelvin - k0) / (k1 - k0))
    return WHITE
