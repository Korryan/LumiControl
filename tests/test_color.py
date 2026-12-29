import pytest

from lumicontrol.core.color import (BLACK, RGB, WHITE, calibrated, hsv_to_rgb, mix, parse_hex, rgb_to_hsv, scale,
                                    uncalibrated)


@pytest.mark.parametrize("rgb, hsv", [
    ((255, 0, 0), (0, 100, 100)), ((0, 255, 0), (120, 100, 100)), ((0, 0, 255), (240, 100, 100)),
    ((255, 255, 255), (0, 0, 100)), ((0, 0, 0), (0, 0, 0)), ((255, 128, 0), (30.1, 100, 100)),
])
def test_known_conversions(rgb, hsv):
    assert rgb_to_hsv(RGB(*rgb)) == pytest.approx(hsv, abs=0.1)
    assert hsv_to_rgb(*hsv) == RGB(*rgb)


def test_round_trip_is_lossless():
    for r in range(0, 256, 15):
        for g in range(0, 256, 15):
            for b in range(0, 256, 15):
                assert hsv_to_rgb(*rgb_to_hsv(RGB(r, g, b))) == RGB(r, g, b)


def test_hue_wraps():
    assert hsv_to_rgb(360, 100) == hsv_to_rgb(0, 100)


def test_scale():
    assert scale(RGB(200, 100, 50), 50) == RGB(100, 50, 25)
    assert scale(WHITE, 0) == BLACK
    assert scale(WHITE, 100) == WHITE


@pytest.mark.parametrize("text, expected", [("#FF8000", RGB(255, 128, 0)), ("ff8000", RGB(255, 128, 0)), ("#fff", WHITE)])
def test_parse_hex(text, expected):
    assert parse_hex(text) == expected


@pytest.mark.parametrize("text", ["", "#12", "#GGGGGG", "red", "#1234567", None, 5])
def test_parse_hex_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_hex(text)


def test_calibration():
    assert calibrated(100, 70) == 70
    assert calibrated(50, 70) == 35
    assert calibrated(0, 70) == 0
    assert calibrated(1, 10) == 1, "a lit device must not go dark by rounding"


def test_calibration_inverse():
    for multiplier in (50, 70, 100):
        for brightness in range(1, 101):
            assert abs(uncalibrated(calibrated(brightness, multiplier), multiplier) - brightness) <= 1


def test_mix_ends():
    assert mix(BLACK, WHITE, 0) == BLACK and mix(BLACK, WHITE, 1) == WHITE
