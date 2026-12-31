"""Small painted controls. They repaint only on interaction or state change."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Property, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QSlider, QToolButton,
                               QVBoxLayout, QWidget)

from ..core.color import RGB, rgb_to_hsv, toned
from . import icons
from .styles import current


def _focus_ring(painter: QPainter, widget: QWidget, rect: QRectF, radius: float) -> None:
    if widget.hasFocus():
        painter.setPen(QPen(QColor(current().text), 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)


class Slider(QSlider):
    """Percent slider with an accent coloured track; wheel changes by 5."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 100)
        self.setSingleStep(1)
        self.setPageStep(10)
        self.setFixedHeight(28)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._accent = QColor(current().accent)
        self._colors: list[QColor] = []
        self.wheel_enabled = True

    def set_accent(self, color: QColor, colors: list[QColor] | None = None) -> None:
        """``colors`` of an effect are blended along the track."""
        colors = colors if colors and len(colors) > 1 else []
        if color != self._accent or colors != self._colors:
            self._accent, self._colors = color, colors
            self.update()

    def _track(self) -> QColor | QLinearGradient:
        if not self._colors:
            return self._accent
        result = QLinearGradient(4, 0, self.width() - 4, 0)
        for index, color in enumerate(self._colors):
            result.setColorAt(index / (len(self._colors) - 1), color)
        return result

    def show_value(self, value: int) -> None:
        """Update from device state without emitting and without fighting a drag."""
        if not self.isSliderDown():
            blocked = self.blockSignals(True)
            self.setValue(value)
            self.blockSignals(blocked)
            self.update()

    def _value_at(self, x: float) -> int:
        span = max(1, self.width() - 20)
        return round(min(max((x - 10) / span, 0), 1) * 100)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.setValue(self._value_at(event.position().x()))
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self.isSliderDown():
            self.setValue(self._value_at(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:
        if self.isSliderDown():
            self.setSliderDown(False)

    def wheelEvent(self, event) -> None:
        if not self.wheel_enabled:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if delta:
            self.setValue(self.value() + (5 if delta > 0 else -5))
        event.accept()

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = self.height() / 2
        x = 10 + (self.width() - 20) * self.value() / 100
        accent = self._track() if self.isEnabled() else QColor(theme.track)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.track))
        painter.drawRoundedRect(QRectF(4, middle - 2, self.width() - 8, 4), 2, 2)
        painter.setBrush(accent)
        painter.drawRoundedRect(QRectF(4, middle - 2, x - 4, 4), 2, 2)
        painter.setBrush(QColor("#454850" if theme.dark else "#FFFFFF"))
        painter.setPen(QPen(QColor(theme.border if not theme.dark else "#55585F"), 1))
        painter.drawEllipse(QPointF(x, middle), 9, 9)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        inner = 6 if self.underMouse() or self.isSliderDown() else 5
        painter.drawEllipse(QPointF(x, middle), inner, inner)
        if self.hasFocus() and not self.isSliderDown():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.text), 1.2))
            painter.drawEllipse(QPointF(x, middle), 11, 11)


class ToneSlider(Slider):
    """Black - unchanged - white. Snaps to the middle; double click resets."""

    LIMIT = 90

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(name, parent)
        self.setRange(-self.LIMIT, self.LIMIT)
        self._color = QColor(255, 255, 255)

    def set_color(self, color: RGB) -> None:
        self._color = QColor(*color)
        self.update()

    def _value_at(self, x: float) -> int:
        span = max(1, self.width() - 20)
        value = round((min(max((x - 10) / span, 0), 1) * 2 - 1) * self.LIMIT)
        return 0 if abs(value) <= 4 else value

    def mouseDoubleClickEvent(self, event) -> None:
        self.setValue(0)
        event.accept()

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle, center = self.height() / 2, self.width() / 2
        x = 10 + (self.width() - 20) * (self.value() + self.LIMIT) / (2 * self.LIMIT)
        track = QLinearGradient(4, 0, self.width() - 4, 0)
        for stop, color in ((0, QColor("#000000")), (.5, self._color), (1, QColor("#FFFFFF"))):
            track.setColorAt(stop, color)
        painter.setPen(QPen(QColor(theme.muted), .8))
        painter.setBrush(track)
        painter.drawRoundedRect(QRectF(4, middle - 3.5, self.width() - 8, 7), 3.5, 3.5)
        painter.drawLine(QPointF(center, middle - 9), QPointF(center, middle - 5))
        painter.setBrush(QColor("#454850" if theme.dark else "#FFFFFF"))
        painter.setPen(QPen(QColor(theme.text if self.hasFocus() else theme.muted), 1.2))
        painter.drawEllipse(QPointF(x, middle), 9, 9)
        painter.setPen(QPen(QColor(theme.muted), .8))
        painter.setBrush(QColor(*toned(RGB(*self._color.getRgb()[:3]), self.value())))
        painter.drawEllipse(QPointF(x, middle), 5.5, 5.5)


class Toggle(QAbstractButton):
    """Windows 11 style switch."""

    def __init__(self, name: str, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 24)
        self._position = 1.0 if checked else 0.0
        self.setChecked(checked)
        self._accent: QColor | None = None
        self._animation = QPropertyAnimation(self, b"position", self)
        self._animation.setDuration(110)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._slide)

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = value
        self.update()

    position = Property(float, _get_position, _set_position)

    def set_accent(self, color: QColor) -> None:
        self._accent = color
        self.update()

    def _slide(self, checked: bool) -> None:
        end = 1.0 if checked else 0.0
        self._animation.stop()
        if self.isVisible():
            self._animation.setStartValue(self._position)
            self._animation.setEndValue(end)
            self._animation.start()
        else:
            self._set_position(end)

    def show_value(self, checked: bool) -> None:
        if checked != self.isChecked():
            blocked = self.blockSignals(True)
            self.setChecked(checked)
            self.blockSignals(blocked)
            self._slide(checked)

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.5, 2.5, 39, 19)
        on = self.isChecked()
        accent = self._accent or QColor(theme.accent)
        if not self.isEnabled():
            accent = QColor(theme.track)
        painter.setPen(QPen(accent if on else QColor(theme.muted), 1.2))
        painter.setBrush(accent if on else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 9.5, 9.5)
        dark_knob = accent.lightnessF() > .55
        knob = QColor("#1A1A1A" if dark_knob else "#FFFFFF") if on else QColor(theme.muted)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob)
        radius = 6.5 if self.underMouse() and self.isEnabled() else 5.8
        painter.drawEllipse(QPointF(11.5 + 19 * self._position, 12), radius, radius)
        _focus_ring(painter, self, QRectF(.7, .7, 40.6, 22.6), 11)


class IconButton(QToolButton):
    """Flat monochrome icon button."""

    def __init__(self, icon: str, tooltip: str, size: int = 32, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon
        self._color: QColor | None = None
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_icon(self, icon: str, tooltip: str | None = None, color: QColor | None = None) -> None:
        self._icon, self._color = icon, color
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)
        self.update()

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.isEnabled() and (self.underMouse() or self.isDown()):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.control if self.isDown() else theme.control_hover))
            painter.drawRoundedRect(rect, 5, 5)
        color = self._color or QColor(theme.text if self.isEnabled() else theme.track)
        size = 20 if self.width() >= 30 else 16
        left, top = (self.width() - size) // 2, (self.height() - size) // 2
        painter.drawPixmap(left, top, icons.pixmap(self._icon, color.name(), size, self.devicePixelRatioF()))
        _focus_ring(painter, self, rect, 5)


class Swatch(QAbstractButton):
    """Round colour sample."""

    picked = Signal(object)

    def __init__(self, color: RGB | None, name: str = "", size: int = 28, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color
        self.selected = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_color(color, name)
        self.clicked.connect(lambda: self.color is not None and self.picked.emit(self.color))

    def set_color(self, color: RGB | None, name: str = "") -> None:
        self.color = color
        self.setEnabled(color is not None)
        text = " ".join(filter(None, (name, color.hex if color else "")))
        self.setToolTip(text)
        self.setAccessibleName(text or "Prázdné místo")
        self.update()

    def set_selected(self, selected: bool) -> None:
        if selected != self.selected:
            self.selected = selected
            self.update()

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center, radius = QPointF(self.width() / 2, self.height() / 2), self.width() / 2 - 1.5
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.color is None:
            painter.setPen(QPen(QColor(theme.border), 1.2, Qt.PenStyle.DashLine))
            painter.drawEllipse(center, radius - 3, radius - 3)
            return
        if self.selected or self.hasFocus():
            painter.setPen(QPen(QColor(theme.text), 1.8))
            painter.drawEllipse(center, radius, radius)
        painter.setPen(QPen(QColor(theme.muted if rgb_to_hsv(self.color)[1] < 12 else theme.border), .8))
        painter.setBrush(QColor(*self.color))
        inner = radius - 2.6 if not self.underMouse() else radius - 1.8
        painter.drawEllipse(center, inner, inner)


class StatusDot(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(8, 16)
        self._color = QColor(current().muted)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(QRectF(.5, 5, 7, 7))


class IconLabel(QWidget):
    def __init__(self, icon: str, size: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon, self._size, self._color = icon, size, None
        self.setFixedSize(size, size)

    def set_color(self, color: QColor | None) -> None:
        self._color = color
        self.update()

    def paintEvent(self, _event) -> None:
        color = self._color or QColor(current().text)
        QPainter(self).drawPixmap(0, 0, icons.pixmap(self._icon, color.name(), self._size, self.devicePixelRatioF()))


class ElidedLabel(QLabel):
    """Single line label that shortens long texts and keeps them in a tooltip."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self.setAccessibleName(text)
        self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width())
        self.setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def minimumSizeHint(self) -> QSize:
        return QSize(20, super().minimumSizeHint().height())


class ComboBox(QComboBox):
    """Combo box with a chevron; the wheel scrolls the page instead of the value."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        chevron = icons.pixmap("chevron_down", current().muted, 16, self.devicePixelRatioF())
        QPainter(self).drawPixmap(self.width() - 24, (self.height() - 16) // 2, chevron)

    def wheelEvent(self, event) -> None:
        event.ignore()


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 10, 14, 10)
        self.body.setSpacing(8)


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        result.setObjectName(name)
    result.setWordWrap(wrap)
    return result


def row(*items: QWidget | int | None, spacing: int = 8) -> QHBoxLayout:
    """Horizontal layout; an int is fixed space and None a stretch."""
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        else:
            layout.addWidget(item)
    return layout


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())
