"""Colour swatches, HSV wheel, HEX input, recent and favourite colours."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QConicalGradient, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..core.color import RGB, hsv_to_rgb, parse_hex, rgb_to_hsv
from ..core.settings_manager import SettingsManager
from .styles import current
from .widgets import IconButton, Swatch, label, row

DEFAULT_COLORS = [
    ("Bílá", RGB(255, 255, 255)), ("Teplá bílá", RGB(255, 180, 107)), ("Oranžová", RGB(255, 120, 20)),
    ("Červená", RGB(255, 0, 0)), ("Růžová", RGB(255, 60, 150)), ("Fialová", RGB(140, 40, 255)),
    ("Modrá", RGB(0, 80, 255)), ("Azurová", RGB(0, 220, 255)), ("Zelená", RGB(0, 230, 70)),
]


class SwatchRow(QWidget):
    picked = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._items = []
        for name, color in DEFAULT_COLORS:
            swatch = Swatch(color, name)
            swatch.picked.connect(self.picked)
            layout.addWidget(swatch)
            self._items.append(swatch)
        layout.addStretch(1)

    def show_color(self, color: RGB | None) -> None:
        for swatch in self._items:
            swatch.set_selected(swatch.color == color)


class ColorWheel(QWidget):
    """Hue is the angle, saturation the distance from the centre."""

    changed = Signal(object)
    released = Signal(object)

    def __init__(self, size: int = 168, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Barevné kolo. Šipky mění odstín a sytost.")
        self._hue, self._saturation = 0.0, 0.0
        self._cache: QPixmap | None = None
        self.dragging = False

    def color(self) -> RGB:
        return hsv_to_rgb(self._hue, self._saturation)

    def show_color(self, color: RGB) -> None:
        if self.dragging or color == self.color():
            return
        hue, self._saturation, _ = rgb_to_hsv(color)
        if self._saturation > 0:
            self._hue = hue
        self.update()

    def _pick(self, position: QPointF) -> None:
        radius = self.width() / 2 - 4
        dx, dy = position.x() - self.width() / 2, self.height() / 2 - position.y()
        self._hue = math.degrees(math.atan2(dy, dx)) % 360
        self._saturation = min(math.hypot(dx, dy) / radius, 1) * 100
        self.update()
        self.changed.emit(self.color())

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = True
            self._pick(event.position())

    def mouseMoveEvent(self, event) -> None:
        if self.dragging:
            self._pick(event.position())

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging:
            self.dragging = False
            self.released.emit(self.color())

    def keyPressEvent(self, event) -> None:
        steps = {Qt.Key.Key_Left: (-5, 0), Qt.Key.Key_Right: (5, 0), Qt.Key.Key_Up: (0, 5), Qt.Key.Key_Down: (0, -5)}
        if event.key() not in steps:
            super().keyPressEvent(event)
            return
        hue, saturation = steps[event.key()]
        self._hue = (self._hue + hue) % 360
        self._saturation = min(max(self._saturation + saturation, 0), 100)
        self.update()
        self.changed.emit(self.color())

    def _wheel(self) -> QPixmap:
        ratio = self.devicePixelRatioF()
        if self._cache is None or self._cache.devicePixelRatio() != ratio:
            pixmap = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            center, radius = QPointF(self.width() / 2, self.height() / 2), self.width() / 2 - 4
            hues = QConicalGradient(center, 0)
            for step in range(13):
                hues.setColorAt(step / 12, QColor(*hsv_to_rgb(step * 30, 100)))
            painter.setBrush(hues)
            painter.drawEllipse(center, radius, radius)
            white = QRadialGradient(center, radius)
            white.setColorAt(0, QColor(255, 255, 255, 255))
            white.setColorAt(1, QColor(255, 255, 255, 0))
            painter.setBrush(white)
            painter.drawEllipse(center, radius, radius)
            painter.end()
            self._cache = pixmap
        return self._cache

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawPixmap(0, 0, self._wheel())
        radius = (self.width() / 2 - 4) * self._saturation / 100
        angle = math.radians(self._hue)
        point = QPointF(self.width() / 2 + radius * math.cos(angle), self.height() / 2 - radius * math.sin(angle))
        painter.setBrush(QColor(*self.color()))
        painter.setPen(QPen(QColor("#202020"), 3.5))
        painter.drawEllipse(point, 7, 7)
        painter.setPen(QPen(QColor("#FFFFFF"), 2))
        painter.drawEllipse(point, 7, 7)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(current().text), 1.2))
            painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))


class ColorPicker(QWidget):
    """Full picker. ``changed`` fires while dragging, ``committed`` at the end."""

    changed = Signal(object)
    committed = Signal(object)

    def __init__(self, settings: SettingsManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._color = RGB(255, 255, 255)
        self.wheel = ColorWheel()
        self.wheel.changed.connect(self._dragged)
        self.wheel.released.connect(self._commit)
        self.hex = QLineEdit()
        self.hex.setMaxLength(7)
        self.hex.setAccessibleName("Barva v zápisu HEX")
        self.hex.editingFinished.connect(self._hex_entered)
        self._favorite = IconButton("star", "Přidat do oblíbených (pravým tlačítkem na barvu ji odeberete)", 30)
        self._favorite.clicked.connect(self._add_favorite)

        side = QVBoxLayout()
        side.setSpacing(6)
        side.addLayout(row(self.hex, self._favorite, spacing=4))
        self._recent = self._grid(side, "Naposledy použité", 6)
        self._favorites = self._grid(side, "Oblíbené", 12)
        side.addStretch(1)
        for swatch in self._favorites:
            swatch.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            swatch.customContextMenuRequested.connect(lambda _p, s=swatch: self._remove_favorite(s.color))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self.wheel, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(side, 1)
        self.refresh()

    def _grid(self, layout: QVBoxLayout, title: str, count: int) -> list[Swatch]:
        layout.addWidget(label(title, "muted"))
        grid = QGridLayout()
        grid.setSpacing(3)
        swatches = []
        for index in range(count):
            swatch = Swatch(None, size=24)
            swatch.picked.connect(self._picked)
            grid.addWidget(swatch, index // 6, index % 6, Qt.AlignmentFlag.AlignLeft)
            swatches.append(swatch)
        grid.setColumnStretch(6, 1)
        layout.addLayout(grid)
        return swatches

    def refresh(self) -> None:
        settings = self._settings.settings
        for swatches, colors in ((self._recent, settings.recent), (self._favorites, settings.favorites)):
            for index, swatch in enumerate(swatches):
                swatch.set_color(parse_hex(colors[index]) if index < len(colors) else None)

    def show_color(self, color: RGB) -> None:
        self._color = color
        self.wheel.show_color(color)
        if not self.hex.hasFocus():
            self.hex.setText(color.hex)
            self.hex.setStyleSheet("")

    def _dragged(self, color: RGB) -> None:
        self._color = color
        self.hex.setText(color.hex)
        self.changed.emit(color)

    def _picked(self, color: RGB) -> None:
        self.show_color(color)
        self.changed.emit(color)
        self.committed.emit(color)

    def _commit(self, color: RGB) -> None:
        settings = self._settings.settings
        settings.recent = [color.hex, *(c for c in settings.recent if c.upper() != color.hex)][:9]
        self._settings.save()
        self.refresh()
        self.committed.emit(color)

    def _hex_entered(self) -> None:
        try:
            color = parse_hex(self.hex.text())
        except ValueError:
            self.hex.setStyleSheet(f"border: 1px solid {current().error};")
            self.hex.setToolTip("Zadejte barvu ve tvaru #RRGGBB.")
            return
        self.hex.setStyleSheet("")
        if color != self._color:
            self._color = color
            self.wheel.show_color(color)
            self.changed.emit(color)
            self._commit(color)

    def _add_favorite(self) -> None:
        settings = self._settings.settings
        settings.favorites = [self._color.hex, *(c for c in settings.favorites if c.upper() != self._color.hex)][:12]
        self._settings.save()
        self.refresh()

    def _remove_favorite(self, color: RGB | None) -> None:
        if color:
            settings = self._settings.settings
            settings.favorites = [c for c in settings.favorites if parse_hex(c) != color]
            self._settings.save()
            self.refresh()


class ColorDialog(QDialog):
    def __init__(self, settings: SettingsManager, color: RGB, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Vyberte barvu")
        self.color = color
        self._swatches, self._picker = SwatchRow(), ColorPicker(settings)
        self._swatches.picked.connect(self._show)
        self._picker.changed.connect(self._show)
        buttons = QDialogButtonBox()
        accept = buttons.addButton("Použít", QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setObjectName("primary")
        buttons.addButton("Zrušit", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        for widget in (self._swatches, self._picker, buttons):
            layout.addWidget(widget)
        self._show(color)

    def _show(self, color: RGB) -> None:
        self.color = color
        self._swatches.show_color(color)
        self._picker.show_color(color)
