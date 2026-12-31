"""Expandable card controlling one device group."""
from __future__ import annotations

from itertools import zip_longest

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QVBoxLayout, QWidget

from ..core.color import RGB, parse_hex
from ..core.effects import Effect, needs_spread, pick_programs
from ..core.lighting_state import GROUP_NAMES, Connection, Group, Snapshot, Tuning
from .color_picker import ColorPicker, SwatchRow
from .controller import Controller
from .effect_editor import EFFECT_NAMES, EffectEditor
from .styles import current, effect_accents, visible_accent
from .widgets import Card, ComboBox, ElidedLabel, IconButton, IconLabel, Slider, StatusDot, Toggle, ToneSlider, label, row

GROUP_ICONS = {Group.PC: "desktop", Group.KEYBOARD: "keyboard", Group.MOUSE: "mouse", Group.TAPO: "strip"}
OWN_COLOR_HINT = "Něco v této skupině má vlastní barvu, proto se to efektu neúčastní."
STATUS_TEXT = {
    Connection.CONNECTED: "Připojeno", Connection.CONNECTING: "Připojování…", Connection.DISCONNECTED: "Odpojeno",
    Connection.AUTH_FAILED: "Vyžaduje přihlášení", Connection.DISABLED: "Nedostupné", Connection.ERROR: "Chyba",
}


def status_color(connection: Connection) -> str:
    theme = current()
    return {Connection.CONNECTED: theme.ok, Connection.CONNECTING: theme.warn, Connection.DISCONNECTED: theme.error,
            Connection.AUTH_FAILED: theme.warn, Connection.ERROR: theme.error}.get(connection, theme.track)


class DeviceCard(Card):
    resized = Signal()
    help_requested = Signal(object)

    def __init__(self, controller: Controller, group: Group, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller, self._group = controller, group
        self._expanded = False
        name = GROUP_NAMES[group]
        self.body.setContentsMargins(12, 7, 8, 7)
        self._icon = IconLabel(GROUP_ICONS[group], 22)
        self._dot, self._status = StatusDot(), ElidedLabel()
        self._status.setObjectName("muted")
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(label(name, "value"))
        texts.addLayout(row(self._dot, self._status, spacing=5))
        self._link = IconButton("link", "", 30)
        self._link.clicked.connect(self._toggle_link)
        self.power = Toggle(f"{name}: zapnuto")
        self.power.toggled.connect(lambda on: controller.do(controller.manager.set_group, group, power=on))
        self._expand = IconButton("chevron_down", f"{name}: podrobnosti", 30)
        self._expand.clicked.connect(self.toggle_details)
        head = row(self._icon, 4, spacing=6)
        head.addLayout(texts, 1)
        for widget in (self._link, self.power, self._expand):
            head.addWidget(widget)
        self.body.addLayout(head)

        self._details = QWidget()
        self._details.hide()
        details = QVBoxLayout(self._details)
        details.setContentsMargins(0, 2, 4, 4)
        details.setSpacing(8)
        self.slider = Slider(f"{name}: jas")
        self._percent = label("", "value")
        self._percent.setMinimumWidth(42)
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider.valueChanged.connect(self._brightness_moved)
        details.addLayout(row(self.slider, self._percent))
        self._effect = EffectEditor(controller.manager.settings_manager, name)
        self._effect.changed.connect(lambda e: controller.do(controller.manager.set_group, group, effect=e))
        self._effect.resized.connect(self.resized)
        details.addWidget(self._effect)
        self._program = label("", "muted", wrap=True)
        self._program.hide()
        details.addWidget(self._program)
        self._join = QPushButton("Zapojit do efektu")
        self._join.setToolTip("Zruší vlastní barvy zařízení a zón v této skupině.")
        self._join.clicked.connect(self._drop_overrides)
        self._join.hide()
        details.addWidget(self._join)
        self._scope = ComboBox()
        # Long device names must not widen the panel; the open list shows them in full.
        self._scope.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._scope.setMinimumContentsLength(8)
        self._scope.setAccessibleName("Pro které zařízení nebo zónu se barva a doladění nastaví")
        self._scope.currentIndexChanged.connect(lambda _i: self._show_color())
        self._reset = QPushButton("Zrušit vlastní")
        self._reset.setToolTip("Zruší vlastní barvu a doladění vybrané položky.")
        self._reset.clicked.connect(self._reset_override)
        scope = row(self._scope, self._reset)
        scope.setStretch(0, 1)
        details.addLayout(scope)
        self._swatches = SwatchRow()
        self._swatches.picked.connect(self._set_color)
        self._more = IconButton("palette", "Barevné kolo", 30)
        self._more.clicked.connect(self._toggle_picker)
        colors = row(self._swatches, self._more, spacing=2)
        colors.setStretch(0, 1)
        details.addLayout(colors)
        hint = label("Doladění zůstane i při změně společné barvy a jasu.", "muted", wrap=True)
        details.addWidget(hint)
        self.tone, self._tone_text = ToneSlider(f"{name}: světlost, od černé po bílou"), label("", "value")
        self.level, self._level_text = Slider(f"{name}: jas doladění"), label("", "value")
        self.level.setRange(1, 100)
        self.tone.setToolTip("Doleva do černé, doprava do bílé. Dvojklik vrátí původní barvu.")
        self.level.setToolTip("Kolik procent zvoleného jasu má zařízení použít.")
        for title, slider, text in (("Světlost", self.tone, self._tone_text), ("Jas", self.level, self._level_text)):
            caption = label(title)
            caption.setFixedWidth(58)
            text.setMinimumWidth(46)
            text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(self._tuning_moved)
            details.addLayout(row(caption, slider, text))
        self._save_timer = QTimer(self, singleShot=True, interval=600)
        self._save_timer.timeout.connect(controller.manager.settings_manager.save)
        self._picker: ColorPicker | None = None
        self._details_layout = details
        self.body.addWidget(self._details)
        self._devices_key: tuple = ()

    # -- layout ---------------------------------------------------------------
    def toggle_details(self) -> None:
        if self._controller.snapshot.status[self._group].connection is Connection.DISABLED:
            self.help_requested.emit(self._group)
            return
        self._expanded = not self._expanded
        self._details.setVisible(self._expanded)
        self._expand.set_icon("chevron_up" if self._expanded else "chevron_down")
        self.resized.emit()

    def _toggle_picker(self) -> None:
        if self._picker is None:        # created on first use to keep startup fast
            self._picker = ColorPicker(self._controller.manager.settings_manager)
            self._picker.hide()
            self._picker.changed.connect(self._set_color)
            self._details_layout.addWidget(self._picker)
        self._picker.setVisible(self._picker.isHidden())
        self._picker.refresh()
        self._show_color()
        self.resized.emit()

    # -- actions -----------------------------------------------------------------
    def _toggle_link(self) -> None:
        linked = not self._controller.snapshot.groups[self._group].linked
        self._controller.do(self._controller.manager.set_linked, self._group, linked)

    def _brightness_moved(self, value: int) -> None:
        self._percent.setText(f"{value} %")
        self._controller.do(self._controller.manager.set_group, self._group, brightness=value)

    def _set_color(self, color: RGB) -> None:
        key = self._scope.currentData()
        manager = self._controller.manager
        if key:
            settings = self._controller.settings
            settings.openrgb_overrides = {**settings.openrgb_overrides, key: color.hex}
            self._controller.do(manager.overrides_changed, self._group)
            self._save_overrides()
        else:
            self._controller.do(manager.set_group, self._group, color=color)

    def _tuning_moved(self) -> None:
        tuning = Tuning(self.tone.value(), self.level.value())
        key = self._scope.currentData() or self._group.value
        self._controller.settings.set_tuning(key, tuning)
        self._show_tuning_text(tuning)
        self._reset.setVisible(True)
        self._controller.do(self._controller.manager.resend, [self._group])
        self._save_timer.start()

    def _show_tuning_text(self, tuning: Tuning) -> None:
        self._tone_text.setText(f"{tuning.tone:+d} %" if tuning.tone else "0 %")
        self._level_text.setText(f"{tuning.level} %")

    def _reset_override(self) -> None:
        settings = self._controller.settings
        settings.set_tuning(self._scope.currentData() or self._group.value, None)
        settings.openrgb_overrides = {k: v for k, v in settings.openrgb_overrides.items()
                                      if k != self._scope.currentData()}
        self._controller.do(self._controller.manager.overrides_changed, self._group)
        self._save_overrides()

    def _save_overrides(self) -> None:
        dragging = self._picker is not None and self._picker.wheel.dragging
        if not dragging:
            self._controller.manager.settings_manager.save()
        self._show_color()

    # -- state ----------------------------------------------------------------------
    def show_snapshot(self, snapshot: Snapshot) -> None:
        state, status = snapshot.groups[self._group], snapshot.status[self._group]
        usable = status.connection is not Connection.DISABLED
        accent, colors = effect_accents(state.effect, state.color)
        self._icon.set_color(accent if usable and state.power else None)
        text = status.message or STATUS_TEXT[status.connection]
        if status.connection is Connection.CONNECTED:
            text = status.devices[0].name if len(status.devices) == 1 else f"Připojeno, zařízení: {len(status.devices)}"
            if state.effect and state.power:
                text = f"{EFFECT_NAMES[state.effect.kind]} · {text}"
        self._status.set_full_text(text)
        self._effect.show_effect(state.effect)
        self._effect.set_accent(accent)
        own = self._own_colors(status.devices) if state.effect and state.effect.own_colors else []
        hint = OWN_COLOR_HINT if own else self._program_hint(state.effect, status.devices)
        if hint != self._program.text() or bool(own) == self._join.isHidden():
            self._program.setText(hint)
            self._program.setVisible(bool(hint))
            self._join.setVisible(bool(own))
            self.resized.emit()
        self._dot.set_color(status_color(status.connection))
        self._link.set_icon("link" if state.linked else "unlink",
                            "Řídí se společným nastavením" if state.linked else "Má vlastní nastavení",
                            None if state.linked else visible_accent(RGB(150, 150, 150)))
        for widget in (self._link, self.power):
            widget.setVisible(usable)
        self._expand.set_icon("info" if not usable else "chevron_up" if self._expanded else "chevron_down",
                              "Jak zařízení zprovoznit" if not usable else "Podrobnosti")
        if not usable and self._expanded:
            self._expanded = False
            self._details.hide()
            self.resized.emit()
        self.power.show_value(state.power)
        self.power.set_accent(accent)
        self.slider.set_accent(accent, colors)
        self.slider.show_value(state.brightness)
        self._percent.setText(f"{self.slider.value()} %")
        self._fill_scope(status.devices)
        self._show_color()

    def _own_colors(self, devices) -> list[str]:
        """Devices and zones with a colour of their own, which effects leave alone."""
        keys = [k for d in devices for k in (d.key, *(z.key for z in d.zones))]
        return [k for k in keys if k in self._controller.settings.openrgb_overrides]

    def _drop_overrides(self) -> None:
        settings = self._controller.settings
        own = self._own_colors(self._controller.snapshot.status[self._group].devices)
        settings.openrgb_overrides = {k: v for k, v in settings.openrgb_overrides.items() if k not in own}
        self._controller.do(self._controller.manager.overrides_changed, self._group)
        self._save_overrides()

    @staticmethod
    def _program_hint(effect: Effect | None, devices) -> str:
        stored = [d for d in devices if not d.caps.direct] if effect else []
        if not effect or not stored:
            return ""
        for device in stored:
            room = dict(zip_longest(device.caps.modes, device.caps.mode_colors, fillvalue=0))
            if device.caps.per_led and needs_spread(effect, room):
                return (f"{device.name} neumí přechod mezi vybranými barvami, proto je ukazuje všechny najednou "
                        "zleva doprava. Barvy se nehýbou.")
            programs = pick_programs(effect, room)
            if not programs:
                return (f"{device.name} v OpenRGB nenabízí efekt s vlastní barvou, proto svítí stálou barvou. "
                        f"Režimy: {', '.join(room)}.")
            if effect.own_colors and room[programs[0]] < len(effect.colors):
                count = room[programs[0]]
                used = "jen první vybranou barvu" if count == 1 else f"jen první vybrané barvy (počet: {count})"
                return (f"{device.name} zvládne ve svém efektu „{programs[0]}“ {used}. "
                        "Kterou, určíš jejich pořadím.")
        return "Efekt běží přímo v zařízení. Tempo i barvy se mohou od ostatních světel lišit."

    def _fill_scope(self, devices) -> None:
        openrgb = [d for d in devices if d.integration == "OpenRGB SDK" or d.integration == "Simulace" and d.zones]
        key = tuple((d.key, d.name, d.zones) for d in openrgb)
        if key != self._devices_key or not self._scope.count():
            self._devices_key = key
            self._scope.blockSignals(True)
            self._scope.clear()
            self._scope.addItem("Celá skupina", None)
            for device in openrgb:
                self._scope.addItem(device.name, device.key)
                if len(device.zones) > 1:
                    for zone in device.zones:
                        if zone.led_count:
                            self._scope.addItem(f"     {zone.name}", zone.key)
                            self._scope.setItemData(self._scope.count() - 1, f"{device.name} – {zone.name}",
                                                    Qt.ItemDataRole.ToolTipRole)
            view = self._scope.view()
            view.setMinimumWidth(min(420, view.sizeHintForColumn(0) + 24))
            self._scope.blockSignals(False)
        self._scope.setVisible(bool(openrgb))

    def _show_color(self) -> None:
        key = self._scope.currentData()
        override = self._controller.settings.openrgb_overrides.get(key) if key else None
        color = parse_hex(override) if override else self._controller.snapshot.groups[self._group].color
        settings, group = self._controller.settings, self._group.value
        own = settings.tuning_of(key or group)
        self._reset.setVisible(override is not None or own is not None)
        # Without its own tuning a zone follows its device and a device its group.
        tuning = settings.tuning_of(key, key.rsplit("/", 1)[0] if key else None, group) or Tuning()
        effect = self._controller.snapshot.groups[self._group].effect
        shown = (color,) if override or not effect else effect.shown_colors(color)
        self.tone.set_color(shown[0])
        self.level.set_accent(visible_accent(shown[0]), [visible_accent(c) for c in shown])
        self.tone.show_value(tuning.tone)
        self.level.show_value(tuning.level)
        self._show_tuning_text(Tuning(self.tone.value(), self.level.value()))
        self._swatches.show_color(None if effect and effect.own_colors and not override else color)
        if self._picker is not None:
            self._picker.show_color(color)
