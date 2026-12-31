"""Compact popup shown above the tray, modelled after Quick Settings."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QPoint, QPropertyAnimation, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QApplication, QGridLayout, QMenu, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from ..core.color import RGB
from ..core.lighting_state import Group, Snapshot
from ..core.profile_manager import Profile
from . import icons
from .color_picker import ColorPicker, SwatchRow
from .controller import Controller
from .device_widget import DeviceCard
from .effect_editor import EffectEditor
from .styles import current, effect_accents, style_window, visible_accent
from .widgets import IconButton, IconLabel, Slider, Toggle, clear_layout, label, row

WIDTH = 400
MARGIN = 12


class ProfileButton(QAbstractButton):
    def __init__(self, profile: Profile, active: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile, self.active = profile, active
        self.setFixedHeight(58)
        self.setMinimumWidth(68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Profil {profile.name} (pravým tlačítkem uložit nebo upravit)")
        self.setAccessibleName(f"Profil {profile.name}" + (", aktivní" if active else ""))

    def paintEvent(self, _event) -> None:
        theme, painter = current(), QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = visible_accent(self.profile.accent)
        rect = self.rect().adjusted(1, 1, -1, -1)
        fill = theme.control_hover if self.underMouse() or self.isDown() else theme.card
        painter.setBrush(QColor(fill))
        focus = self.hasFocus()
        painter.setPen(QPen(QColor(theme.text) if focus else accent if self.active else QColor(theme.border),
                            1.6 if self.active or focus else 1))
        painter.drawRoundedRect(rect, 7, 7)
        painter.drawPixmap((self.width() - 20) // 2, 9,
                           icons.pixmap(self.profile.icon, accent.name(), 20, self.devicePixelRatioF()))
        painter.setPen(QColor(theme.text))
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        name = painter.fontMetrics().elidedText(self.profile.name, Qt.TextElideMode.ElideRight, self.width() - 8)
        painter.drawText(QRect(0, 33, self.width(), 18), Qt.AlignmentFlag.AlignCenter, name)


class QuickPanel(QWidget):
    settings_requested = Signal(str)
    new_profile_requested = Signal()
    edit_profile_requested = Signal(str)

    def __init__(self, controller: Controller) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("LumiControl")
        self.setFixedWidth(WIDTH)
        self._controller = controller
        self._hidden_at = 0.0
        self._anchor: QRect | None = None
        self._picker: ColorPicker | None = None
        self.keep_open = False      # used by tests and screenshots

        self._bulb = IconLabel("bulb", 22)
        self._badge = label("SIMULACE", "badge")
        self._badge.setFixedHeight(20)
        self._badge.setToolTip("Běží simulovaná zařízení, skutečná světla se neovládají.")
        self._badge.setVisible(controller.snapshot.mock)
        settings = IconButton("settings", "Nastavení")
        settings.clicked.connect(lambda: self._open_settings(""))
        self._master = Toggle("Všechna světla")
        self._master.setToolTip("Zapnout nebo vypnout všechna světla")
        self._master.toggled.connect(lambda on: controller.do(controller.manager.set_all_power, on))
        header = row(self._bulb, label("LumiControl", "appname"), self._badge, None, settings, self._master)

        self._slider = Slider("Společný jas")
        self._slider.valueChanged.connect(self._brightness_moved)
        self._percent = label("", "value")
        self._percent.setMinimumWidth(42)
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sun = IconLabel("brightness")
        sun.setToolTip("Společný jas pro všechna propojená zařízení")
        brightness = row(sun, self._slider, self._percent)

        self._swatches = SwatchRow()
        self._swatches.picked.connect(self._set_color)
        self._more = IconButton("palette", "Barevné kolo a vlastní barvy")
        self._more.clicked.connect(self._toggle_picker)
        colors = row(self._swatches, self._more, spacing=2)
        colors.setStretch(0, 1)

        self._effect = EffectEditor(controller.manager.settings_manager, "Společný")
        self._effect.changed.connect(lambda e: controller.do(controller.manager.set_global_effect, e))
        self._effect.resized.connect(self._fit_later)

        self._content = QWidget()
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(16, 12, 16, 16)
        self._content_layout.setSpacing(10)
        for part in (header, brightness, colors):
            self._content_layout.addLayout(part)
        self._content_layout.addWidget(self._effect)
        self.cards = {group: DeviceCard(controller, group) for group in Group}
        cards = QVBoxLayout()
        cards.setSpacing(6)
        for card in self.cards.values():
            card.resized.connect(self._fit_later)
            card.help_requested.connect(self._help)
            cards.addWidget(card)
        self._content_layout.addLayout(cards)
        self._save = QPushButton("Uložit současné nastavení")
        self._save.setToolTip("Uloží barvy, jas a efekty všech světel do profilu.")
        self._save.clicked.connect(self._show_save_menu)
        self._content_layout.addLayout(row(label("Profily", "value"), None, self._save))
        self._profiles = QGridLayout()
        self._profiles.setSpacing(6)
        self._content_layout.addLayout(self._profiles)
        self._content_layout.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(120)
        self._profile_key: tuple = ()
        controller.snapshot_changed.connect(self._on_snapshot)
        controller.profiles_changed.connect(self._refresh_profiles)
        self.show_snapshot(controller.snapshot)

    # -- visibility -----------------------------------------------------------------
    def toggle(self, anchor: QRect | None = None) -> None:
        """Open or close. The click on the tray icon itself already closed it."""
        if self.isVisible():
            self.hide()
        elif time.monotonic() - self._hidden_at > 0.25:
            self.open(anchor)

    def open(self, anchor: QRect | None = None) -> None:
        self._anchor = anchor
        self.show_snapshot(self._controller.snapshot)
        style_window(self, popup=True)
        self._fit()
        self.setWindowOpacity(0)
        self.show()
        self._fit()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self.raise_()
        self.activateWindow()

    def hideEvent(self, event) -> None:
        self._hidden_at = time.monotonic()
        super().hideEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.WindowDeactivate and not self.keep_open:
            QTimer.singleShot(60, self._dismiss)
        return super().event(event)

    def _dismiss(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and QApplication.activePopupWidget() is None:
            self.hide()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()

    def _fit_later(self) -> None:
        QTimer.singleShot(0, self._fit)

    def _fit(self) -> None:
        anchor = self._anchor if self._anchor and self._anchor.isValid() else QRect(QCursor.pos(), QCursor.pos())
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        self._content_layout.activate()
        wanted = self._content_layout.sizeHint().height()
        height = min(wanted, screen.availableGeometry().height() - 2 * MARGIN)
        # The scroll bar takes space from the content, so the window grows instead of cutting the right edge.
        bar = self._scroll.verticalScrollBar().sizeHint().width() if height < wanted else 0
        width = max(WIDTH, self._content.minimumSizeHint().width()) + bar
        self.setFixedSize(width, height)
        self.move(popup_position(screen.geometry(), screen.availableGeometry(), anchor, width, height))

    # -- actions ------------------------------------------------------------------------
    def _open_settings(self, page: str) -> None:
        self.hide()
        self.settings_requested.emit(page)

    def _help(self, group: Group) -> None:
        self._open_settings("tapo" if group is Group.TAPO else "openrgb" if group is Group.PC else "compat")

    def _brightness_moved(self, value: int) -> None:
        self._percent.setText(f"{value} %")
        self._controller.do(self._controller.manager.set_global_brightness, value)

    def _set_color(self, color: RGB) -> None:
        self._controller.do(self._controller.manager.set_global_color, color)

    def _toggle_picker(self) -> None:
        if self._picker is None:
            self._picker = ColorPicker(self._controller.manager.settings_manager)
            self._picker.hide()
            self._picker.changed.connect(self._set_color)
            self._content_layout.insertWidget(self._content_layout.indexOf(self._effect), self._picker)
        self._picker.setVisible(self._picker.isHidden())
        self._picker.refresh()
        self._picker.show_color(self._controller.snapshot.color)
        self._fit_later()

    # -- profiles -----------------------------------------------------------------------------
    def _save_to(self, profile: Profile) -> None:
        def done(_result, error) -> None:
            if error:
                self._save.setText("Uložení se nezdařilo")
            else:
                self._save.setText(f"Uloženo: {profile.name}"[:32])
                self._controller.profiles_changed.emit()
            QTimer.singleShot(2500, lambda: self._save.setText("Uložit současné nastavení"))

        async def save() -> None:
            self._controller.manager.save_to_profile(profile.id)
        self._controller.run_async(save(), done)

    def _save_menu(self) -> QMenu:
        """The profile meant for the user's own look comes first, the others ask for one more click."""
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        profiles = [p for p in self._controller.profiles.profiles if p.id != "off"]
        own = next((p for p in profiles if p.id == "custom"), None)
        if own:
            menu.addAction(f"Do profilu {own.name}", lambda: self._save_to(own))
        menu.addAction("Jako nový profil…", self._new_profile)
        others = menu.addMenu("Přepsat jiný profil")
        for profile in profiles:
            if profile is not own:
                others.addAction(profile.name, lambda p=profile: self._save_to(p))
        return menu

    def _show_save_menu(self) -> None:
        self._save_menu().popup(self._save.mapToGlobal(QPoint(0, self._save.height() + 2)))

    def _new_profile(self) -> None:
        self.hide()
        self.new_profile_requested.emit()

    def _profile_menu(self, button: ProfileButton, position: QPoint) -> None:
        profile, menu = button.profile, QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if profile.id != "off":
            menu.addAction("Uložit sem současné nastavení", lambda: self._save_to(profile))
        menu.addAction("Upravit…", lambda: (self.hide(), self.edit_profile_requested.emit(profile.id)))
        menu.popup(button.mapToGlobal(position))

    # -- state ------------------------------------------------------------------------------
    def _on_snapshot(self, snapshot: Snapshot) -> None:
        if self.isVisible():        # nothing is rendered while hidden
            self.show_snapshot(snapshot)

    def show_snapshot(self, snapshot: Snapshot) -> None:
        accent, colors = effect_accents(snapshot.effect, snapshot.color)
        self._bulb.set_color(accent if snapshot.any_on else None)
        self._master.show_value(snapshot.any_on)
        self._master.set_accent(accent)
        self._slider.set_accent(accent, colors)
        self._slider.show_value(snapshot.brightness)
        self._percent.setText(f"{self._slider.value()} %")
        self._swatches.show_color(None if snapshot.effect and snapshot.effect.own_colors else snapshot.color)
        self._effect.show_effect(snapshot.effect)
        self._effect.set_accent(accent)
        if self._picker is not None:
            self._picker.show_color(snapshot.color)
        for card in self.cards.values():
            card.show_snapshot(snapshot)
        self._refresh_profiles()

    def _refresh_profiles(self) -> None:
        active = self._controller.snapshot.active_profile
        profiles = self._controller.profiles.profiles
        key = (active, tuple((p.id, p.name, p.icon, p.accent) for p in profiles))
        if key == self._profile_key:
            return
        self._profile_key = key
        clear_layout(self._profiles)
        for index, profile in enumerate(profiles):
            button = ProfileButton(profile, profile.id == active)
            button.clicked.connect(lambda _c=False, pid=profile.id: self._controller.do(
                self._controller.manager.activate_profile, pid))
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda p, b=button: self._profile_menu(b, p))
            self._profiles.addWidget(button, index // 5, index % 5)
        self._fit_later()


def popup_position(screen: QRect, available: QRect, anchor: QRect, width: int, height: int) -> QPoint:
    """Place the popup next to the tray for any taskbar edge, inside the screen."""
    x = anchor.center().x() - width // 2
    y = available.bottom() - height - MARGIN + 1            # taskbar at the bottom or hidden
    if available.top() > screen.top():                      # taskbar at the top
        y = available.top() + MARGIN
    elif available.left() > screen.left():                  # left
        x, y = available.left() + MARGIN, anchor.center().y() - height // 2
    elif available.right() < screen.right():                # right
        x, y = available.right() - width - MARGIN + 1, anchor.center().y() - height // 2
    x = min(max(x, available.left() + MARGIN), available.right() - width - MARGIN + 1)
    y = min(max(y, available.top() + MARGIN), available.bottom() - height - MARGIN + 1)
    return QPoint(x, y)
