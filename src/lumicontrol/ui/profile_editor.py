"""Dialog for creating and editing one lighting profile."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..core.color import RGB
from ..core.lighting_state import GROUP_NAMES, Group, GroupState
from ..core.profile_manager import PROFILE_ICONS, Profile
from .color_picker import ColorDialog
from .controller import Controller
from .device_widget import GROUP_ICONS
from .effect_editor import effect_combo, with_kind
from .styles import visible_accent
from .widgets import Card, IconButton, IconLabel, Slider, Swatch, Toggle, label, row


class _GroupRow(Card):
    def __init__(self, controller: Controller, group: Group, state: GroupState) -> None:
        super().__init__()
        self._settings = controller.manager.settings_manager
        self._state = replace(state)
        self.toggle = Toggle(f"{GROUP_NAMES[group]}: zapnuto", state.power)
        self.slider = Slider(f"{GROUP_NAMES[group]}: jas")
        self.slider.setValue(state.brightness)
        self._percent = label(f"{state.brightness} %", "value")
        self._percent.setMinimumWidth(42)
        self.slider.valueChanged.connect(lambda v: self._percent.setText(f"{v} %"))
        self.swatch = Swatch(state.color, "Barva", 30)
        self.swatch.picked.connect(self._choose)
        self.effect = effect_combo(f"{GROUP_NAMES[group]}: efekt")
        name = label(GROUP_NAMES[group], "value")
        name.setMinimumWidth(86)
        self.body.addLayout(row(IconLabel(GROUP_ICONS[group]), name, self.effect, self.swatch, self.slider, self._percent, self.toggle))
        self.toggle.toggled.connect(self._enable)
        self.show_state(state)

    def _enable(self, on: bool) -> None:
        self.slider.setEnabled(on)
        self.swatch.setEnabled(on)
        self.effect.setEnabled(on)

    def _choose(self, color: RGB) -> None:
        dialog = ColorDialog(self._settings, color, self)
        if dialog.exec():
            self.swatch.set_color(dialog.color, "Barva")
            self.slider.set_accent(visible_accent(dialog.color))

    def show_state(self, state: GroupState) -> None:
        self._state = replace(state)
        self.toggle.setChecked(state.power)
        self.slider.setValue(state.brightness)
        self.slider.set_accent(visible_accent(state.color))
        self.swatch.set_color(state.color, "Barva")
        self.effect.setCurrentIndex(self.effect.findData(state.effect.kind if state.effect else ""))
        self._enable(state.power)

    def state(self) -> GroupState:
        return GroupState(self.toggle.isChecked(), self.swatch.color, self.slider.value(), self._state.linked,
                          with_kind(self._state.effect, self.effect.currentData()))


class ProfileEditor(QDialog):
    def __init__(self, controller: Controller, profile: Profile | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        current = controller.snapshot.groups
        self.profile = profile or Profile("", "star", controller.snapshot.color, {g: replace(s) for g, s in current.items()},
                                          overrides=dict(controller.settings.openrgb_overrides))
        self._overrides = self.profile.overrides
        self.setWindowTitle("Upravit profil" if profile else "Nový profil")
        self.setMinimumWidth(660)
        self._name = QLineEdit(self.profile.name)
        self._name.setMaxLength(40)
        self._name.setPlaceholderText("Název profilu")
        self._name.textChanged.connect(self._validate)
        self._accent = Swatch(self.profile.accent, "Barva ikony", 30)
        self._accent.picked.connect(self._choose_accent)
        self._icon = self.profile.icon
        self._icons = {}
        icons_row = row(spacing=2)
        for name in PROFILE_ICONS:
            button = IconButton(name, "Ikona profilu", 34)
            button.clicked.connect(lambda _c=False, n=name: self._choose_icon(n))
            self._icons[name] = button
            icons_row.addWidget(button)
        icons_row.addStretch(1)
        icons_row.addWidget(self._accent)
        self._rows = {g: _GroupRow(controller, g, self.profile.groups.get(g, GroupState())) for g in Group}
        capture = QPushButton("Převzít současné nastavení světel")
        capture.clicked.connect(self._capture)
        buttons = QDialogButtonBox()
        self._save = buttons.addButton("Uložit", QDialogButtonBox.ButtonRole.AcceptRole)
        self._save.setObjectName("primary")
        buttons.addButton("Zrušit", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(self._name)
        layout.addLayout(icons_row)
        for item in self._rows.values():
            layout.addWidget(item)
        layout.addWidget(label("Rychlost a barvy efektu nastavíte v panelu. Pak je sem převezměte tlačítkem níže.", "muted",
                               wrap=True))
        layout.addLayout(row(capture, None))
        layout.addWidget(buttons)
        self._choose_icon(self._icon)
        self._validate()

    def _validate(self) -> None:
        self._save.setEnabled(bool(self._name.text().strip()))

    def _choose_icon(self, name: str) -> None:
        self._icon = name
        for key, button in self._icons.items():
            button.set_icon(key, color=visible_accent(self._accent.color) if key == name else None)

    def _choose_accent(self, color: RGB) -> None:
        dialog = ColorDialog(self._controller.manager.settings_manager, color, self)
        if dialog.exec():
            self._accent.set_color(dialog.color, "Barva ikony")
            self._choose_icon(self._icon)

    def _capture(self) -> None:
        for group, item in self._rows.items():
            item.show_state(self._controller.snapshot.groups[group])
        self._overrides = dict(self._controller.settings.openrgb_overrides)

    def _accept(self) -> None:
        self.profile = Profile(self._name.text().strip(), self._icon, self._accent.color,
                               {g: r.state() for g, r in self._rows.items()}, self.profile.id, self._overrides)
        self.accept()
