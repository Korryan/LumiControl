"""Monochrome vector icons drawn on a 24x24 grid (original artwork)."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_ICONS = {
    "bulb": '<path d="M8.2 14.6A6.5 6.5 0 1 1 15.8 14.6C14.9 15.3 14.5 16 14.5 17H9.5C9.5 16 9.1 15.3 8.2 14.6Z"/><path d="M9.8 20H14.2"/>',
    "power": '<path d="M12 3.5V11.5"/><path d="M7 6.6A7.5 7.5 0 1 0 17 6.6"/>',
    "settings": '<path d="M4 7H13M17 7H20M4 17H7M11 17H20"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "brightness": '<circle cx="12" cy="12" r="3.8"/><path d="M12 3V5M12 19V21M3 12H5M19 12H21M5.6 5.6L7 7M17 17L18.4 18.4M18.4 5.6L17 7M7 17L5.6 18.4"/>',
    "link": '<path d="M10 14A4 4 0 0 0 15.7 14.2L18.8 11.1A4 4 0 0 0 13.1 5.4L11.8 6.7"/><path d="M14 10A4 4 0 0 0 8.3 9.8L5.2 12.9A4 4 0 0 0 10.9 18.6L12.2 17.3"/>',
    "unlink": '<path d="M15.7 14.2L18.8 11.1A4 4 0 0 0 13.1 5.4L11.8 6.7"/><path d="M8.3 9.8L5.2 12.9A4 4 0 0 0 10.9 18.6L12.2 17.3"/><path d="M4 4L20 20"/>',
    "chevron_down": '<path d="M7 10L12 15L17 10"/>',
    "chevron_up": '<path d="M7 14L12 9L17 14"/>',
    "palette": '<path d="M12 4A8 8 0 1 0 12 20C13.3 20 13.8 19.1 13.4 18.1C12.8 16.6 13.7 15.5 15.2 15.5H17A3 3 0 0 0 20 12.4C20 7.6 16.4 4 12 4Z"/><circle cx="8.3" cy="11" r=".6"/><circle cx="11.3" cy="8" r=".6"/><circle cx="15.3" cy="9.3" r=".6"/>',
    "desktop": '<rect x="3.5" y="5" width="17" height="11" rx="1.6"/><path d="M12 16V19.5M8.5 19.5H15.5"/>',
    "keyboard": '<rect x="2.8" y="6.5" width="18.4" height="11" rx="1.8"/><path d="M6.5 10H6.6M10 10H10.1M13.8 10H13.9M17.4 10H17.5M8 14H16"/>',
    "mouse": '<rect x="7" y="3.5" width="10" height="17" rx="5"/><path d="M12 7V10.5"/>',
    "strip": '<rect x="2.8" y="9" width="18.4" height="6" rx="1.6"/><path d="M6.5 12H6.6M10.1 12H10.2M13.8 12H13.9M17.4 12H17.5"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 3V5M12 19V21M3 12H5M19 12H21M5.6 5.6L7 7M17 17L18.4 18.4M18.4 5.6L17 7M7 17L5.6 18.4"/>',
    "sunset": '<path d="M7 16A5 5 0 0 1 17 16"/><path d="M3 16H4.5M19.5 16H21M5.6 9.6L6.7 10.7M18.4 9.6L17.3 10.7M12 4V8M9.8 6L12 8.2L14.2 6M6 19.5H18"/>',
    "gamepad": '<path d="M8 7.5H16A5 5 0 0 1 20.8 11.4L21.3 14.8A2.6 2.6 0 0 1 16.8 16.9L15.3 15.2H8.7L7.2 16.9A2.6 2.6 0 0 1 2.7 14.8L3.2 11.4A5 5 0 0 1 8 7.5Z"/><path d="M8.3 9.8V12.8M6.8 11.3H9.8M15 10.4H15.1M17 12.3H17.1"/>',
    "film": '<rect x="3.5" y="5" width="17" height="14" rx="1.8"/><path d="M8 5V19M16 5V19M3.5 12H8M16 12H20.5M3.5 8.5H8M3.5 15.5H8M16 8.5H20.5M16 15.5H20.5"/>',
    "moon": '<path d="M19.5 14.2A8 8 0 0 1 9.8 4.5A8 8 0 1 0 19.5 14.2Z"/>',
    "star": '<path d="M12 4L14.4 9.1L20 9.8L15.9 13.6L17 19.2L12 16.4L7 19.2L8.1 13.6L4 9.8L9.6 9.1Z"/>',
    "heart": '<path d="M12 19.5C5.5 15.2 3.8 12 3.8 9.2A4.2 4.2 0 0 1 12 7.8A4.2 4.2 0 0 1 20.2 9.2C20.2 12 18.5 15.2 12 19.5Z"/>',
    "book": '<path d="M12 7C10 5.5 7 5.2 4 5.5V18C7 17.7 10 18 12 19.5C14 18 17 17.7 20 18V5.5C17 5.2 14 5.5 12 7Z"/><path d="M12 7V19.5"/>',
    "colors": '<circle cx="12" cy="8.8" r="4.8"/><circle cx="8.6" cy="14.6" r="4.8"/><circle cx="15.4" cy="14.6" r="4.8"/>',
    "save": '<path d="M5 4.5H16L19.5 8V19.5H5Z"/><path d="M8.5 4.5V9H14.5V4.5M8.5 19.5V13.5H16V19.5"/>',
    "plus": '<path d="M12 5V19M5 12H19"/>',
    "close": '<path d="M6 6L18 18M18 6L6 18"/>',
    "refresh": '<path d="M19.5 12A7.5 7.5 0 1 1 17 6.4"/><path d="M17.5 3V7H13.5"/>',
    "check": '<path d="M5 12.5L10 17.5L19 7.5"/>',
    "trash": '<path d="M5 7H19M9.5 7V4.5H14.5V7M7 7L7.8 19.5H16.2L17 7M10.5 10.5V16M13.5 10.5V16"/>',
    "edit": '<path d="M5 19L6 15L15.8 5.2A2 2 0 0 1 18.8 8.2L9 18Z"/>',
    "up": '<path d="M12 19V5M6 11L12 5L18 11"/>',
    "down": '<path d="M12 5V19M6 13L12 19L18 13"/>',
    "clock": '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12L15 14"/>',
    "info": '<circle cx="12" cy="12" r="8"/><path d="M12 11V16M12 8H12.1"/>',
    "chip": '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M10 3.5V7M14 3.5V7M10 17V20.5M14 17V20.5M3.5 10H7M3.5 14H7M17 10H20.5M17 14H20.5"/>',
}


def svg(name: str, color: str, stroke: float = 1.6, fill: str = "none") -> bytes:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{fill}" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{_ICONS[name]}</svg>').encode()


@lru_cache(maxsize=512)
def pixmap(name: str, color: str, size: int, ratio: float = 1.0) -> QPixmap:
    result = QPixmap(QSize(round(size * ratio), round(size * ratio)))
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg(name, color))).render(painter, QRectF(0, 0, result.width(), result.height()))
    painter.end()
    result.setDevicePixelRatio(ratio)
    return result


def icon(name: str, color: str) -> QIcon:
    result = QIcon()
    for size in (16, 20, 24, 32, 48):
        for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected, QIcon.Mode.Active):    # no style tint
            result.addPixmap(pixmap(name, color, size), mode)
    return result


def app_pixmap(size: int) -> QPixmap:
    """Application icon: a lit bulb on a rounded dark tile."""
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#23262E"))
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * .22, size * .22)
    margin = size * .1
    data = svg("bulb", "#FFB45A", 1.9 if size <= 32 else 1.5, "#5A4024")
    QSvgRenderer(QByteArray(data)).render(painter, QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
    painter.end()
    return result
