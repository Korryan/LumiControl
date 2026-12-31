"""Fluent-inspired theme shared by all windows."""
from __future__ import annotations

import ctypes
import winreg
from dataclasses import dataclass

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget

from ..core.color import RGB, rgb_to_hsv, hsv_to_rgb
from ..core.effects import Effect


@dataclass(frozen=True)
class Theme:
    dark: bool
    window: str
    card: str
    card_hover: str
    control: str
    control_hover: str
    border: str
    text: str
    muted: str
    track: str
    accent: str
    on_accent: str
    ok: str = "#5CB85C"
    warn: str = "#E0A030"
    error: str = "#E0564F"


DARK = Theme(True, "#202226", "#2B2D32", "#32353B", "#36393F", "#40444B", "#3A3D43", "#F5F5F5", "#A9ADB5", "#5B5F67",
             "#6CB4EE", "#0B1A26")
LIGHT = Theme(False, "#F3F3F5", "#FFFFFF", "#F7F7F9", "#EDEEF1", "#E3E5E9", "#DFE1E6", "#1B1B1F", "#5D616A", "#A4A8B0",
              "#0F62AC", "#FFFFFF", "#2E8B3D", "#A86B00", "#C2362F")
_current = DARK


def current() -> Theme:
    return _current


def _registry_light(value: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, value)[0] == 1
    except OSError:
        return False


def taskbar_is_light() -> bool:
    return _registry_light("SystemUsesLightTheme")


def apply_theme(app: QApplication, name: str) -> Theme:
    global _current
    light = name == "light" or name == "system" and _registry_light("AppsUseLightTheme")
    _current = LIGHT if light else DARK
    app.setStyle("Fusion")
    app.setStyleSheet(_qss(_current))
    for widget in app.topLevelWidgets():
        if widget.internalWinId():
            style_window(widget)
        for child in (widget, *widget.findChildren(QWidget)):
            refresh = getattr(child, "retheme", None)
            if refresh:
                refresh()
            child.update()
    return _current


def style_window(widget: QWidget, *, popup: bool = False) -> None:
    """Native Windows 11 corners, shadow and title bar colour via DWM."""
    hwnd = int(widget.winId())
    dwm = ctypes.windll.dwmapi

    def attribute(number: int, value: int) -> None:
        data = ctypes.c_int(value)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), number, ctypes.byref(data), ctypes.sizeof(data))

    attribute(20, int(_current.dark))       # DWMWA_USE_IMMERSIVE_DARK_MODE
    if popup:
        attribute(33, 2)                    # DWMWA_WINDOW_CORNER_PREFERENCE = ROUND
        border = QColor(_current.border)
        attribute(34, border.red() | border.green() << 8 | border.blue() << 16)   # DWMWA_BORDER_COLOR


def visible_accent(color: RGB) -> QColor:
    """Lighting colour adjusted so that it stays readable on the theme."""
    hue, saturation, _ = rgb_to_hsv(color)
    if _current.dark:
        rgb = hsv_to_rgb(hue, min(saturation, 78), 100)
    elif saturation < 12:
        rgb = RGB(110, 114, 122)
    else:
        rgb = hsv_to_rgb(hue, max(saturation, 70), 78)
    return QColor(*rgb)


def effect_accents(effect: Effect | None, base: RGB) -> tuple[QColor, list[QColor]]:
    """Main colour and all colours of a light, so that controls show what really shines."""
    colors = [visible_accent(c) for c in effect.shown_colors(base)] if effect else [visible_accent(base)]
    return colors[0], colors


def _qss(t: Theme) -> str:
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 13px; color: {t.text}; outline: 0; }}
    QWidget#window, QDialog, QMainWindow {{ background: {t.window}; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 22px; font-weight: 600; }}
    QLabel#section {{ font-weight: 600; font-size: 14px; }}
    QLabel#appname {{ font-weight: 600; font-size: 14px; }}
    QLabel#muted {{ color: {t.muted}; font-size: 12px; }}
    QLabel#value {{ font-weight: 600; }}
    QLabel#badge {{ background: #E0A030; color: #1B1200; border-radius: 4px; padding: 1px 6px; font-size: 11px; font-weight: 600; }}
    QFrame#card {{ background: {t.card}; border: 1px solid {t.border}; border-radius: 8px; }}
    QFrame#line {{ background: {t.border}; max-height: 1px; border: 0; }}
    QPushButton {{ background: {t.control}; border: 1px solid {t.border}; border-radius: 5px; padding: 6px 14px; }}
    QPushButton:hover {{ background: {t.control_hover}; }}
    QPushButton:pressed {{ background: {t.card}; }}
    QPushButton:disabled {{ color: {t.muted}; background: {t.card}; }}
    QPushButton:focus {{ border-color: {t.accent}; }}
    QPushButton#primary {{ background: {t.accent}; color: {t.on_accent}; border-color: {t.accent}; font-weight: 600; }}
    QLineEdit, QComboBox, QSpinBox, QTimeEdit, QKeySequenceEdit QLineEdit, QPlainTextEdit {{
        background: {t.control}; border: 1px solid {t.border}; border-radius: 5px; padding: 5px 8px;
        selection-background-color: {t.accent}; selection-color: {t.on_accent}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{ border: 1px solid {t.accent}; }}
    QKeySequenceEdit {{ background: transparent; border: 0; }}
    QComboBox::drop-down {{ border: 0; width: 26px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox QAbstractItemView {{ background: {t.card}; border: 1px solid {t.border}; selection-background-color: {t.control_hover};
        selection-color: {t.text}; }}
    QListWidget {{ background: transparent; border: 0; }}
    QListWidget::item {{ padding: 9px 10px; border-radius: 5px; margin: 1px 0; }}
    QListWidget::item:hover {{ background: {t.card_hover}; }}
    QListWidget::item:selected {{ background: {t.control}; color: {t.text}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: 0; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t.track}; border-radius: 2px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
    QMenu {{ background: {t.card}; border: 1px solid {t.border}; border-radius: 8px; padding: 4px; }}
    QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {t.control_hover}; }}
    QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 8px; }}
    QToolTip {{ background: {t.card}; color: {t.text}; border: 1px solid {t.border}; padding: 4px 6px; }}
    """
