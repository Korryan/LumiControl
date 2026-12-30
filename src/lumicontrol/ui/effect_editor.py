"""Choice of an effect, its speed and its colours."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..core.color import RGB
from ..core.effects import BREATHE, CYCLE, DEFAULT_SECONDS, MAX_COLORS, MAX_SECONDS, MIN_SECONDS, TWINKLE, WAVE, Effect
from ..core.settings_manager import SettingsManager
from .color_picker import ColorPicker, SwatchRow
from .widgets import ComboBox, IconButton, Slider, Swatch, clear_layout, label, row

EFFECT_NAMES = {"": "Stálá barva", CYCLE: "Přechod barev", WAVE: "Vlna", BREATHE: "Dýchání", TWINKLE: "Třpyt"}
EFFECT_HELP = {CYCLE: "Celé zařízení plynule mění barvu.", WAVE: "Barvy putují po jednotlivých LED.",
               BREATHE: "Zvolená barva pomalu slábne a sílí.", TWINKLE: "Jednotlivé LED se náhodně rozsvěcují."}
CAPTION = 58
CHIP_HELP = "Klepnutím změníte, pravým tlačítkem odeberete"
SUGGESTED = (RGB(255, 0, 0), RGB(0, 80, 255), RGB(0, 230, 70), RGB(255, 120, 20), RGB(140, 40, 255), RGB(0, 220, 255))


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
    return round(100 * Effect(CYCLE, seconds).pace)


def format_seconds(seconds: int) -> str:
    return f"{seconds} s" if seconds < 60 else f"{seconds / 60:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " min"


class EffectEditor(QWidget):
    changed = Signal(object)        # Effect or None
    resized = Signal()

    def __init__(self, settings: SettingsManager, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings, self._effect = settings, None
        self._shape: tuple = ()          # nothing laid out yet
        self._selected: int | None = None       # colour being edited
        self._swatches: list[Swatch] = []
        self._picker: ColorPicker | None = None     # created on first use to keep startup fast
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
        self._editing = QWidget()
        self._editing.hide()
        layout.addWidget(self._editing)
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

    def _add_color(self) -> None:
        """One colour cannot change into anything, so a rainbow is replaced by two."""
        if not self._effect or len(self._effect.colors) >= MAX_COLORS:
            return
        used = self._effect.colors
        colors = (*used, next(c for c in SUGGESTED if c not in used)) if used else SUGGESTED[:2]
        self._selected = len(colors) - 1
        self._change(replace(self._effect, colors=colors))

    def _select(self, index: int | None) -> None:
        self._selected = None if index == self._selected else index
        self._show_picker()

    def _color_picked(self, color: RGB) -> None:
        if self._effect and self._selected is not None and self._selected < len(self._effect.colors):
            colors = list(self._effect.colors)
            colors[self._selected] = color
            self._change(replace(self._effect, colors=tuple(colors)))

    def _remove_color(self, index: int) -> None:
        if self._effect and index < len(self._effect.colors):
            colors = self._effect.colors[:index] + self._effect.colors[index + 1:]
            self._selected = None
            self._change(replace(self._effect, colors=colors if len(colors) > 1 else ()))

    def _show_picker(self) -> None:
        """The picker is part of the panel: colours show on the lights at once and nothing is blocked."""
        colors = self._effect.colors if self._effect and self._effect.own_colors else ()
        if self._selected is not None and self._selected >= len(colors):
            self._selected = None
        for index, chip in enumerate(self._swatches):
            chip.set_selected(index == self._selected)
        if self._selected is not None and self._picker is None:
            self._build_picker()
        if self._picker is None:
            return
        if self._selected is not None:
            self._presets.show_color(colors[self._selected])
            self._picker.show_color(colors[self._selected])
        if self._editing.isHidden() != (self._selected is None):
            self._picker.refresh()
            self._editing.setVisible(self._selected is not None)
            self.resized.emit()

    def _build_picker(self) -> None:
        self._presets, self._picker = SwatchRow(), ColorPicker(self._settings)
        self._presets.picked.connect(self._color_picked)
        self._picker.changed.connect(self._color_picked)
        remove, done = QPushButton("Odebrat barvu"), QPushButton("Hotovo")
        remove.clicked.connect(lambda: self._selected is not None and self._remove_color(self._selected))
        done.clicked.connect(lambda: self._select(None))
        layout = QVBoxLayout(self._editing)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(8)
        layout.addWidget(self._presets)
        layout.addWidget(self._picker)
        layout.addLayout(row(remove, None, done))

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
        colors = effect.colors if effect and effect.own_colors else ()
        shape = (effect.own_colors, len(colors)) if effect else (None,)
        if shape != self._shape:
            self._shape = shape
            self._speed_row.setVisible(effect is not None)
            self._color_row.setVisible(bool(effect and effect.own_colors))
            self._fill_colors(colors)
            self.resized.emit()
        for chip, color in zip(self._swatches, colors):
            if chip.color != color:
                chip.set_color(color, CHIP_HELP)
        self._show_picker()

    def _fill_colors(self, colors: tuple[RGB, ...]) -> None:
        clear_layout(self._chips)
        self._swatches = [Swatch(color, CHIP_HELP, 26) for color in colors]
        if not colors:
            self._chips.addWidget(label("Celá duha", "muted"))
        for index, chip in enumerate(self._swatches):
            chip.clicked.connect(lambda _c=False, i=index: self._select(i))
            chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chip.customContextMenuRequested.connect(lambda _p, i=index: self._remove_color(i))
            self._chips.addWidget(chip)
        self._chips.addStretch(1)
        if colors:
            rainbow = IconButton("close", "Zpět na celou duhu", 28)
            rainbow.clicked.connect(lambda: self._effect and self._change(replace(self._effect, colors=())))
            self._chips.addWidget(rainbow)
        add = IconButton("plus", "Přidat vlastní barvu", 28)
        add.setEnabled(len(colors) < MAX_COLORS)
        add.clicked.connect(self._add_color)
        self._chips.addWidget(add)

    def set_accent(self, color: QColor) -> None:
        self.speed.set_accent(color)
