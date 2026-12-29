"""Choice of an effect, its speed and its colours."""
from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..core.color import RGB
from ..core.effects import BREATHE, CYCLE, DEFAULT_SECONDS, MAX_COLORS, MAX_SECONDS, MIN_SECONDS, TWINKLE, WAVE, Effect
from ..core.settings_manager import SettingsManager
from .color_picker import ColorDialog
from .widgets import ComboBox, IconButton, Slider, Swatch, clear_layout, label, row

EFFECT_NAMES = {"": "Stálá barva", CYCLE: "Přechod barev", WAVE: "Vlna", BREATHE: "Dýchání", TWINKLE: "Třpyt"}
EFFECT_HELP = {CYCLE: "Celé zařízení plynule mění barvu.", WAVE: "Barvy putují po jednotlivých LED.",
               BREATHE: "Zvolená barva pomalu slábne a sílí.", TWINKLE: "Jednotlivé LED se náhodně rozsvěcují."}
CAPTION = 58


def effect_combo(name: str) -> ComboBox:
    combo = ComboBox()
    combo.setAccessibleName(name)
    for kind, title in EFFECT_NAMES.items():
        combo.addItem(title, kind)
        combo.setItemData(combo.count() - 1, EFFECT_HELP.get(kind), Qt.ItemDataRole.ToolTipRole)
    return combo


def with_kind(effect: Effect | None, kind: str) -> Effect | None:
    """Switch the kind; colours are kept, the speed starts at a value that suits the new effect."""
    if not kind:
        return None
    if effect and effect.kind == kind:
        return effect
    return Effect(kind, DEFAULT_SECONDS[kind], effect.colors if effect else ())


def speed_to_seconds(speed: int) -> int:
    """Logarithmic: 0 is the slowest, 100 the fastest."""
    return round(MAX_SECONDS * (MIN_SECONDS / MAX_SECONDS) ** (speed / 100))


def seconds_to_speed(seconds: int) -> int:
    return round(100 * math.log(MAX_SECONDS / seconds) / math.log(MAX_SECONDS / MIN_SECONDS))


def format_seconds(seconds: int) -> str:
    return f"{seconds} s" if seconds < 60 else f"{seconds / 60:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " min"


class EffectEditor(QWidget):
    changed = Signal(object)        # Effect or None
    resized = Signal()

    def __init__(self, settings: SettingsManager, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings, self._effect = settings, None
        self._shape: tuple = ()          # nothing laid out yet
        self.combo = effect_combo(f"{name}: efekt")
        self.combo.currentIndexChanged.connect(self._kind_chosen)
        self.speed = Slider(f"{name}: rychlost efektu")
        self.speed.setToolTip("Jak dlouho trvá jeden celý průběh. Doprava je rychleji.")
        self.speed.valueChanged.connect(self._speed_moved)
        self._time = label("", "value")
        self._time.setMinimumWidth(54)
        self._time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._speed_row, self._color_row = QWidget(), QWidget()
        self._line(self._speed_row, "Rychlost", self.speed, self._time)
        self._chips = QHBoxLayout()
        self._chips.setSpacing(4)
        colors = self._line(self._color_row, "Barvy")
        colors.addLayout(self._chips, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        first = row(self._caption("Efekt"), self.combo)
        first.setStretch(1, 1)
        layout.addLayout(first)
        layout.addWidget(self._speed_row)
        layout.addWidget(self._color_row)
        self.show_effect(None)

    @staticmethod
    def _caption(text: str) -> QWidget:
        result = label(text)
        result.setFixedWidth(CAPTION)
        return result

    def _line(self, holder: QWidget, title: str, *widgets: QWidget) -> QHBoxLayout:
        layout = row(self._caption(title), *widgets)
        layout.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(layout)
        return layout

    # -- actions ----------------------------------------------------------------
    def _change(self, effect: Effect | None) -> None:
        self.show_effect(effect)
        self.changed.emit(effect)

    def _kind_chosen(self) -> None:
        self._change(with_kind(self._effect, self.combo.currentData()))

    def _speed_moved(self, value: int) -> None:
        if self._effect:
            self._effect = replace(self._effect, seconds=speed_to_seconds(value))
            self._time.setText(format_seconds(self._effect.seconds))
            self.changed.emit(self._effect)

    def _ask_color(self, color: RGB) -> RGB | None:
        window = self.window()
        pinned = getattr(window, "keep_open", None)
        if pinned is not None:
            window.keep_open = True         # the panel must not close under its own dialog
        try:
            dialog = ColorDialog(self._settings, color, self)
            return dialog.color if dialog.exec() else None
        finally:
            if pinned is not None:
                window.keep_open = pinned
                window.activateWindow()

    def _edit_color(self, index: int | None) -> None:
        effect = self._effect
        if not effect:
            return
        colors = list(effect.colors)
        chosen = self._ask_color(colors[index] if index is not None else RGB(255, 120, 20))
        if chosen is None:
            return
        if index is None:
            colors.append(chosen)
        else:
            colors[index] = chosen
        self._change(replace(effect, colors=tuple(colors)))

    def _remove_color(self, index: int) -> None:
        if self._effect:
            colors = self._effect.colors
            self._change(replace(self._effect, colors=colors[:index] + colors[index + 1:]))

    # -- state ---------------------------------------------------------------------
    def show_effect(self, effect: Effect | None) -> None:
        self._effect = effect
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(self.combo.findData(effect.kind if effect else ""))
        self.combo.blockSignals(False)
        self.combo.setToolTip(EFFECT_HELP.get(effect.kind, "") if effect else "")
        if effect:
            self.speed.show_value(seconds_to_speed(effect.seconds))
            self._time.setText(format_seconds(effect.seconds))
        shape = (effect.own_colors, effect.colors) if effect else (None,)
        if shape == self._shape:
            return
        self._shape = shape
        self._speed_row.setVisible(effect is not None)
        self._color_row.setVisible(bool(effect and effect.own_colors))
        clear_layout(self._chips)
        if effect and effect.own_colors:
            self._fill_colors(effect)
        self.resized.emit()

    def _fill_colors(self, effect: Effect) -> None:
        if not effect.colors:
            self._chips.addWidget(label("Celá duha", "muted"))
        for index, color in enumerate(effect.colors):
            chip = Swatch(color, "Klepnutím změníte, pravým tlačítkem odeberete", 26)
            chip.clicked.connect(lambda _c=False, i=index: self._edit_color(i))
            chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chip.customContextMenuRequested.connect(lambda _p, i=index: self._remove_color(i))
            self._chips.addWidget(chip)
        self._chips.addStretch(1)
        if effect.colors:
            rainbow = IconButton("close", "Zpět na celou duhu", 28)
            rainbow.clicked.connect(lambda: self._change(replace(effect, colors=())))
            self._chips.addWidget(rainbow)
        add = IconButton("plus", "Přidat vlastní barvu", 28)
        add.setEnabled(len(effect.colors) < MAX_COLORS)
        add.clicked.connect(lambda: self._edit_color(None))
        self._chips.addWidget(add)

    def set_accent(self, color: QColor) -> None:
        self.speed.set_accent(color)
