"""Settings window with one page per topic."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTime, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QKeySequenceEdit,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea,
                               QSpinBox, QStackedWidget, QTimeEdit, QVBoxLayout, QWidget)

from .. import __version__
from ..core.lighting_state import GROUP_NAMES, Connection, DeviceInfo, Group, Snapshot, Support, Tuning
from ..core.settings_manager import valid_host
from ..core.storage import data_dir
from ..services import startup_manager
from ..services.compatibility import build_rows, to_text
from ..services.credential_manager import SecureStorageUnavailable
from ..services.hotkey_manager import parse_shortcut
from ..services.usb_inventory import list_usb_inputs
from . import icons
from .controller import Controller
from .device_widget import GROUP_ICONS, STATUS_TEXT, status_color
from .profile_editor import ProfileEditor
from .styles import current, visible_accent
from .update_card import UpdateCard
from .widgets import Card, ComboBox, IconButton, IconLabel, Slider, StatusDot, Toggle, clear_layout, label, row

POLICIES = [("keep", "Zachovat aktuální stav zařízení"), ("last", "Obnovit poslední nastavení"),
            ("profile", "Použít vybraný profil"), ("off", "Spustit se zhasnutým osvětlením")]
HOTKEYS = [("toggle", "Zapnout nebo vypnout všechna světla"), ("panel", "Otevřít ovládací panel"),
           ("brighter", "Zvýšit jas"), ("dimmer", "Snížit jas"), ("next_profile", "Další profil")]


def ask(parent: QWidget, title: str, text: str, accept: str) -> bool:
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, QMessageBox.StandardButton.NoButton, parent)
    button = box.addButton(accept, QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton("Zrušit", QMessageBox.ButtonRole.RejectRole))
    box.exec()
    return box.clickedButton() is button


def notify(parent: QWidget, title: str, text: str) -> None:
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, QMessageBox.StandardButton.NoButton, parent)
    box.addButton("Zavřít", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


class LoginDialog(QDialog):
    """Local credentials form. Nothing entered here is logged or put in files."""

    def __init__(self, secure: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Přihlášení k účtu Tapo")
        self.setMinimumWidth(420)
        self._user, self._password = QLineEdit(), QLineEdit()
        self._user.setPlaceholderText("E-mail účtu Tapo")
        self._password.setPlaceholderText("Heslo")
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._remember = Toggle("Uložit přihlášení", secure)
        self._remember.setEnabled(secure)
        note = ("Údaje se uloží do Správce pověření systému Windows. Posílají se jen přímo LED pásku v místní síti."
                if secure else "Zabezpečené úložiště Windows není dostupné. Přihlášení platí jen do ukončení aplikace.")
        buttons = QDialogButtonBox()
        self._ok = buttons.addButton("Přihlásit", QDialogButtonBox.ButtonRole.AcceptRole)
        self._ok.setObjectName("primary")
        buttons.addButton("Zrušit", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(label(note, "muted", wrap=True))
        layout.addWidget(self._user)
        layout.addWidget(self._password)
        layout.addLayout(row(label("Zapamatovat přihlášení"), None, self._remember))
        layout.addWidget(buttons)
        for field in (self._user, self._password):
            field.textChanged.connect(self._validate)
        self._validate()

    def _validate(self) -> None:
        self._ok.setEnabled(bool(self._user.text().strip() and self._password.text()))

    def take(self) -> tuple[str, str, bool]:
        """Return the values and clear the form."""
        result = self._user.text().strip(), self._password.text(), self._remember.isChecked()
        self._password.clear()
        return result


class Page(QScrollArea):
    def __init__(self, title: str, intro: str = "") -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.box = QVBoxLayout(content)
        self.box.setContentsMargins(24, 20, 24, 24)
        self.box.setSpacing(8)
        self.box.addWidget(label(title, "title"))
        if intro:
            self.box.addWidget(label(intro, "muted", wrap=True))
        self.box.addSpacing(4)
        self.setWidget(content)

    def section(self, text: str) -> None:
        self.box.addSpacing(8)
        self.box.addWidget(label(text, "section"))

    def option(self, title: str, description: str, *controls: QWidget) -> Card:
        card = Card()
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(label(title, wrap=True))
        if description:
            texts.addWidget(label(description, "muted", wrap=True))
        line = QHBoxLayout()
        line.setSpacing(10)
        line.addLayout(texts, 1)
        for control in controls:
            line.addWidget(control)
        card.body.addLayout(line)
        self.box.addWidget(card)
        return card


class SettingsWindow(QWidget):
    theme_changed = Signal()
    hotkeys_changed = Signal()
    logging_changed = Signal()
    quit_requested = Signal()

    PAGES = [("general", "Obecné", "settings"), ("compat", "Zařízení a kompatibilita", "chip"),
             ("openrgb", "Počítač a OpenRGB", "desktop"), ("tapo", "LED pásek Tapo", "strip"),
             ("lighting", "Jas a přechody", "brightness"), ("profiles", "Profily", "star"),
             ("startup", "Spuštění a vypnutí", "power"), ("automation", "Automatizace a zkratky", "clock"),
             ("about", "O aplikaci", "info")]

    def __init__(self, controller: Controller) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("LumiControl – nastavení")
        self.resize(940, 680)
        self.setMinimumSize(760, 480)
        self._controller, self._settings = controller, controller.settings
        self._usb: list | None = None
        self._nav = QListWidget()
        self._nav.setFixedWidth(230)
        self._stack = QStackedWidget()
        self._pages: dict[str, Page] = {}
        for key, title, _icon in self.PAGES:
            page = getattr(self, f"_build_{key}")(title)
            page.box.addStretch(1)
            self._pages[key] = page
            self._stack.addWidget(page)
            self._nav.addItem(QListWidgetItem(title))
        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._nav.setCurrentRow(0)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 14, 0, 0)
        layout.addWidget(self._nav)
        layout.addWidget(self._stack, 1)
        self.retheme()
        controller.snapshot_changed.connect(self._on_snapshot)
        self._devices_key: tuple = ()

    def retheme(self) -> None:
        for index, (_key, _title, icon) in enumerate(self.PAGES):
            self._nav.item(index).setIcon(icons.icon(icon, current().text))

    def open_page(self, key: str = "") -> None:
        if key:
            self._nav.setCurrentRow([p[0] for p in self.PAGES].index(key))
        self._usb = None
        self._devices_key = ()
        self.show()
        self._on_snapshot(self._controller.snapshot)
        self.raise_()
        self.activateWindow()

    # -- helpers ------------------------------------------------------------------
    def _switch(self, page: Page, title: str, description: str, name: str,
                after: Callable[[], None] | None = None) -> Toggle:
        toggle = Toggle(title, getattr(self._settings, name))

        def changed(on: bool) -> None:
            setattr(self._settings, name, on)
            self._controller.save_settings()
            if after:
                after()
        toggle.toggled.connect(changed)
        page.option(title, description, toggle)
        return toggle

    def _combo(self, items: list[tuple[str, str]], value: str, changed: Callable[[str], None], name: str) -> QComboBox:
        combo = ComboBox()
        combo.setAccessibleName(name)
        for key, text in items:
            combo.addItem(text, key)
        combo.setCurrentIndex(max(0, combo.findData(value)))
        combo.currentIndexChanged.connect(lambda _i: changed(combo.currentData()))
        return combo

    def _reconnect(self, adapter: str) -> None:
        self._controller.do(self._controller.manager.reconnect_adapter, adapter)

    # -- general ------------------------------------------------------------------------
    def _build_general(self, title: str) -> Page:
        page = Page(title)

        def theme(value: str) -> None:
            self._settings.theme = value
            self._controller.save_settings()
            self.theme_changed.emit()
        page.option("Vzhled aplikace", "", self._combo(
            [("dark", "Tmavý"), ("light", "Světlý"), ("system", "Podle systému")], self._settings.theme, theme, "Vzhled"))
        self._switch(page, "Diagnostický protokol", "Ukládá se jen do tohoto počítače. Hesla, e-maily a MAC adresy se "
                     "z něj odstraňují.", "logging_enabled", self.logging_changed.emit)
        folder = QPushButton("Kopírovat cestu")
        folder.clicked.connect(lambda: QGuiApplication.clipboard().setText(str(data_dir(self._controller.manager.mock))))
        page.option("Složka s nastavením", str(data_dir(self._controller.manager.mock)), folder)
        if self._controller.manager.mock:
            page.section("Simulovaná zařízení")
            for runtime in self._controller.manager.runtimes:
                toggle = Toggle(f"Výpadek: {runtime.adapter.name}")
                toggle.toggled.connect(lambda on, a=runtime.adapter: setattr(a, "failing", on))
                page.option(f"Simulovat výpadek: {runtime.adapter.name}", "", toggle)
        return page

    # -- compatibility -----------------------------------------------------------------------
    def _build_compat(self, title: str) -> Page:
        page = Page(title, "Co aplikace na tomto počítači skutečně našla. „Zjištěno“ znamená, že to hlásí rozhraní "
                    "zařízení, ne že to někdo vyzkoušel.")
        refresh, copy = QPushButton("Znovu načíst"), QPushButton("Kopírovat přehled")
        refresh.clicked.connect(self._rescan)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(to_text(self._rows())))
        page.box.addLayout(row(refresh, copy, None))
        self._compat_box = QVBoxLayout()
        self._compat_box.setSpacing(8)
        page.box.addLayout(self._compat_box)
        return page

    def _rescan(self) -> None:
        self._usb = None
        self._controller.do(self._controller.manager.reconnect)
        self._fill_compat()

    def _devices(self) -> list[DeviceInfo]:
        return [d for status in self._controller.snapshot.status.values() for d in status.devices]

    def _rows(self):
        if self._usb is None:
            self._usb = [] if self._controller.manager.mock else list_usb_inputs()
        return build_rows(self._devices(), self._usb, self._settings.tested_devices)

    def _fill_compat(self) -> None:
        clear_layout(self._compat_box)
        rows = self._rows()
        if not rows:
            self._compat_box.addWidget(label("Žádné zařízení zatím nebylo nalezeno.", "muted"))
        theme = current()
        colors = {Support.FULL: theme.ok, Support.PARTIAL: theme.warn, Support.NONE: theme.error}
        for item in rows:
            card = Card()
            dot = StatusDot()
            dot.set_color(colors.get(item.support, theme.muted))
            card.body.addLayout(row(label(item.name, "value", wrap=False), None, dot, label(item.support.value)))
            facts = [("Výrobce", item.vendor), ("Připojení", item.connection), ("VID:PID", item.vid_pid),
                     ("Stav", item.status), ("Barva RGB", item.color), ("Jas", item.brightness),
                     ("Uložení profilu", item.storage), ("Barva po zapnutí PC", item.persistence),
                     ("Ovládání", item.integration)]
            columns = QHBoxLayout()
            columns.setSpacing(20)
            for start in range(0, 9, 3):
                column = QVBoxLayout()
                column.setSpacing(6)
                for key, value in facts[start:start + 3]:
                    cell = QVBoxLayout()
                    cell.setSpacing(0)
                    cell.addWidget(label(key, "muted"))
                    cell.addWidget(label(value, wrap=True))
                    column.addLayout(cell)
                column.addStretch(1)
                columns.addLayout(column, 1)
            card.body.addLayout(columns)
            if item.note:
                card.body.addWidget(label(item.note, "muted", wrap=True))
            if item.integration != "Žádná":
                tested = Toggle("Fyzicky vyzkoušeno", item.tested)
                tested.toggled.connect(lambda on, k=item.key: self._set_member("tested_devices", k, on))
                card.body.addLayout(row(label("Ovládání je fyzicky vyzkoušené a funguje"), None, tested))
            self._compat_box.addWidget(card)

    def _set_member(self, name: str, key: str, member: bool) -> None:
        values = [v for v in getattr(self._settings, name) if v != key]
        setattr(self._settings, name, [*values, key] if member else values)
        self._controller.save_settings()

    # -- OpenRGB ----------------------------------------------------------------------------------
    def _build_openrgb(self, title: str) -> Page:
        page = Page(title, "Osvětlení počítače se ovládá přes OpenRGB. V OpenRGB otevřete záložku „SDK Server“ a klikněte "
                    "na „Start Server“. Počet LED na ventilátorech nastavte také v OpenRGB.")
        self._openrgb_status = self._status_card(page)
        self._switch(page, "Používat OpenRGB", "", "openrgb_enabled", lambda: self._reconnect("OpenRGB"))
        host, port = QLineEdit(self._settings.openrgb_host), QSpinBox()
        host.setFixedWidth(140)
        port.setRange(1, 65535)
        port.setValue(self._settings.openrgb_port)
        port.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

        def apply() -> None:
            if not valid_host(host.text().strip()):
                host.setText(self._settings.openrgb_host)
                return
            new = (host.text().strip(), port.value())
            if new != (self._settings.openrgb_host, self._settings.openrgb_port):
                self._settings.openrgb_host, self._settings.openrgb_port = new
                self._controller.save_settings()
                self._reconnect("OpenRGB")
        host.editingFinished.connect(apply)
        port.editingFinished.connect(apply)
        page.option("Adresa SDK serveru", "Výchozí hodnota je 127.0.0.1 a port 6742.", host, port)
        choose = QPushButton("Vybrat…")
        self._path_card = page.option("Program OpenRGB", self._settings.openrgb_path or "Cesta není nastavená.", choose)

        def pick() -> None:
            path, _ = QFileDialog.getOpenFileName(self, "Vyberte OpenRGB.exe", self._settings.openrgb_path, "OpenRGB (*.exe)")
            if path:
                self._settings.openrgb_path = path
                self._controller.save_settings()
                self._path_card.findChildren(type(label("")))[1].setText(path)
        choose.clicked.connect(pick)
        self._switch(page, "Spustit OpenRGB na pozadí, když neběží", "Spustí se bez práv správce, takže nemusí najít paměti "
                     "a grafickou kartu. Spolehlivější je systémová služba OpenRGB 1.x.", "openrgb_autostart")
        self._switch(page, "Windows Dynamic Lighting", "Jen pro zařízení se standardem HID LampArray. Windows je dovolí "
                     "ovládat pouze při aktivním okně aplikace.", "dynamic_lighting_enabled",
                     lambda: self._reconnect("Dynamic Lighting"))
        page.section("Nalezená zařízení a zóny")
        self._device_box = QVBoxLayout()
        self._device_box.setSpacing(8)
        page.box.addLayout(self._device_box)
        return page

    def _status_card(self, page: Page) -> tuple[StatusDot, object]:
        dot, text = StatusDot(), label("", wrap=True)
        card = Card()
        line = row(dot, text)
        line.setStretch(1, 1)
        card.body.addLayout(line)
        page.box.addWidget(card)
        return dot, text

    def _fill_devices(self) -> None:
        clear_layout(self._device_box)
        devices = [d for d in self._devices() if d.zones]
        if not devices:
            self._device_box.addWidget(label("Zatím žádná. Zkontrolujte připojení k OpenRGB.", "muted"))
        for device in devices:
            card = Card()
            enabled = Toggle(f"Ovládat {device.name}", device.key not in self._settings.openrgb_disabled)
            enabled.toggled.connect(lambda on, d=device: self._set_controlled(d.key, d.group, on))
            card.body.addLayout(row(IconLabel(GROUP_ICONS[device.group]), label(device.name, "value"), None, enabled))
            modes = [("", "Automaticky (doporučeno)"), *((m, m) for m in device.caps.modes)]
            combo = self._combo(modes, self._settings.openrgb_modes.get(device.key, ""),
                                lambda m, d=device: self._set_mode(d, m), "Režim osvětlení")
            card.body.addLayout(row(label("Režim osvětlení"), None, combo))
            for zone in device.zones:
                toggle = Toggle(f"Ovládat zónu {zone.name}", zone.key not in self._settings.openrgb_disabled)
                toggle.setEnabled(zone.led_count > 0)
                toggle.toggled.connect(lambda on, k=zone.key, g=device.group: self._set_controlled(k, g, on))
                count = f"LED: {zone.led_count}" if zone.led_count else "počet LED není nastavený v OpenRGB"
                card.body.addLayout(row(12, label(zone.name), label(count, "muted"), None, toggle))
            save = QPushButton("Uložit nastavení do paměti zařízení")
            save.setEnabled(device.caps.hardware_save)
            save.setToolTip("" if device.caps.hardware_save else "OpenRGB u tohoto zařízení nehlásí podporu uložení.")
            save.clicked.connect(lambda _c=False, d=device: self._save_hardware(d))
            card.body.addLayout(row(None, save))
            self._device_box.addWidget(card)

    def _set_controlled(self, key: str, group: Group, on: bool) -> None:
        self._set_member("openrgb_disabled", key, not on)
        self._controller.do(self._controller.manager.resend, [group])

    def _set_mode(self, device: DeviceInfo, mode: str) -> None:
        modes = {k: v for k, v in self._settings.openrgb_modes.items() if k != device.key}
        self._settings.openrgb_modes = {**modes, device.key: mode} if mode else modes
        self._controller.save_settings()
        self._controller.do(self._controller.manager.resend, [device.group])

    def _save_hardware(self, device: DeviceInfo) -> None:
        state = self._controller.snapshot.groups[device.group]
        look = f"barva {state.color.hex}, jas {state.brightness} %" if state.power else "zhasnuto"
        if not ask(self, "Uložit do paměti zařízení?",
                   f"Do zařízení {device.name} se trvale zapíše jedna barva pro všechny jeho zóny: {look}.\n\n"
                   "Přepíše se tím nastavení uložené v řadiči, i to z programu Armoury Crate. Paměť má omezený počet "
                   "zápisů, proto ukládejte jen konečné nastavení.", "Uložit do zařízení"):
            return

        def done(_result, error) -> None:
            if error:
                notify(self, "Uložení se nezdařilo", str(error) or "Zařízení neodpovědělo.")
            else:
                notify(self, "Příkaz k uložení byl odeslán",
                       "Výsledek ověřte tak, že počítač vypnete, odpojíte od napájení a znovu zapnete.")
        self._controller.run_async(self._controller.manager.save_to_hardware(device.key), done)

    # -- Tapo --------------------------------------------------------------------------------------
    def _build_tapo(self, title: str) -> Page:
        page = Page(title, "Pásek se ovládá přímo v místní síti. Změny z mobilní aplikace se převezmou, nepřepisují se.")
        self._tapo_status = self._status_card(page)
        retry = QPushButton("Zkusit znovu")
        retry.clicked.connect(lambda: self._reconnect("Tapo"))
        page.option("Připojení", "Použijte po změně nastavení v aplikaci Tapo.", retry)
        self._switch(page, "Používat LED pásek", "", "tapo_enabled", lambda: self._reconnect("Tapo"))
        self._host = QLineEdit(self._settings.tapo_host)
        self._host.setPlaceholderText("např. 192.168.1.50")
        self._host.setFixedWidth(160)
        self._host.returnPressed.connect(self._save_host)
        save, self._find = QPushButton("Použít"), QPushButton("Vyhledat v síti")
        save.clicked.connect(self._save_host)
        self._find.clicked.connect(self._discover)
        page.option("IP adresa pásku", "V routeru pásku nastavte stálou adresu, aby se neměnila.", self._host, save)
        page.option("Vyhledání", "Pošle dotaz do místní sítě. Windows se může zeptat na povolení ve firewallu.", self._find)
        self._found_box = QVBoxLayout()
        page.box.addLayout(self._found_box)
        self._login_button, self._forget = QPushButton("Přihlásit…"), QPushButton("Odstranit")
        self._login_button.clicked.connect(self._login)
        self._forget.clicked.connect(self._forget_login)
        account = page.option("Účet Tapo", "Stejný e-mail a heslo jako v mobilní aplikaci. Ukládá se do Správce pověření "
                              "Windows.", self._login_button, self._forget)
        self._account = label("", "value", wrap=True)
        self._account.setTextFormat(Qt.TextFormat.PlainText)
        account.body.addWidget(self._account)
        self._show_account()
        interval = QSpinBox()
        interval.setRange(5, 600)
        interval.setSuffix(" s")
        interval.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        interval.setValue(self._settings.tapo_poll_seconds)

        def changed(value: int) -> None:
            self._settings.tapo_poll_seconds = value
            self._controller.save_settings()
        interval.valueChanged.connect(changed)
        page.option("Jak často zjišťovat stav", "Tak rychle se tu projeví změna z mobilní aplikace.", interval)
        return page

    def _save_host(self) -> None:
        host = self._host.text().strip()
        if not valid_host(host):
            notify(self, "Neplatná adresa", "Zadejte IP adresu z místní sítě, například 192.168.1.50.")
            return
        if host != self._settings.tapo_host:
            self._settings.tapo_connection = {}
        self._settings.tapo_host = host
        self._settings.tapo_enabled = True
        for toggle in self._pages["tapo"].findChildren(Toggle):
            toggle.show_value(True)
        self._controller.save_settings()
        self._reconnect("Tapo")

    def _discover(self) -> None:
        self._find.setEnabled(False)
        self._find.setText("Hledám…")
        clear_layout(self._found_box)

        def done(found, error) -> None:
            self._find.setEnabled(True)
            self._find.setText("Vyhledat v síti")
            if error or not found:
                self._found_box.addWidget(label(str(error) if error else "Nic se nenašlo. Zadejte IP adresu ručně, najdete "
                                                "ji v aplikaci Tapo v informacích o zařízení.", "muted", wrap=True))
                return
            for item in found:
                button = QPushButton("Vybrat")
                button.setEnabled(item.supported)
                button.clicked.connect(lambda _c=False, h=item.host: (self._host.setText(h), self._save_host()))
                card = Card()
                extra = "" if item.supported else " – nepodporované"
                card.body.addLayout(row(IconLabel("strip"), label(f"{item.model} ({item.host}){extra}"), None, button))
                self._found_box.addWidget(card)

        async def search():
            from ..devices.tapo_controller import discover_devices     # slow import, not needed at start
            return await discover_devices()
        self._controller.run_async(search(), done)

    def _show_account(self) -> None:
        """Say whether a login is stored, independently of the connection state."""
        stored = self._controller.credentials.get()
        self._account.setText(f"Přihlašovací údaje jsou zadané: {stored[0]}" if stored else "Přihlašovací údaje nejsou zadané.")
        self._login_button.setText("Změnit…" if stored else "Přihlásit…")
        self._forget.setEnabled(stored is not None)

    def _login(self) -> None:
        dialog = LoginDialog(self._controller.credentials.secure_storage_available, self)
        if dialog.exec():
            try:
                self._controller.credentials.store(*dialog.take())
            except SecureStorageUnavailable:
                notify(self, "Přihlášení se neuložilo", "Zabezpečené úložiště Windows není dostupné. Přihlášení platí do "
                       "ukončení aplikace a nikam se nezapsalo.")
            self._show_account()
            self._reconnect("Tapo")

    def _forget_login(self) -> None:
        if ask(self, "Odstranit přihlášení?", "Uložený e-mail a heslo účtu Tapo se smažou ze Správce pověření Windows. "
               "LED pásek se odpojí, dokud se znovu nepřihlásíte.", "Odstranit"):
            self._controller.credentials.delete()
            self._show_account()
            self._reconnect("Tapo")

    # -- lighting --------------------------------------------------------------------------------------
    def _build_lighting(self, title: str) -> Page:
        page = Page(title, "Stejné procento může na každém zařízení svítit jinak silně. Násobič to vyrovná. "
                    "Světlost a jednotlivá zařízení (například ventilátory) doladíte v panelu po rozbalení skupiny.")
        self._levels = {}
        for group in Group:
            slider, value = Slider(f"Násobič jasu: {GROUP_NAMES[group]}"), label("", "value")
            slider.setRange(1, 100)
            slider.wheel_enabled = False      # the wheel scrolls the page here
            slider.setFixedWidth(240)
            slider.setValue((self._settings.tuning_of(group.value) or Tuning()).level)
            self._levels[group] = slider, value
            value.setFixedWidth(46)
            value.setText(f"{slider.value()} %")

            def changed(number: int, g: Group = group, text=value) -> None:
                text.setText(f"{number} %")
                tuning = self._settings.tuning_of(g.value) or Tuning()
                self._settings.set_tuning(g.value, replace(tuning, level=number))
                self._controller.do(self._controller.manager.resend, [g])
                self._save_timer.start()
            slider.valueChanged.connect(changed)
            page.option(GROUP_NAMES[group], "", slider, value)
        self._save_timer = QTimer(self, singleShot=True, interval=600)
        self._save_timer.timeout.connect(self._controller.save_settings)

        def transition(value: str) -> None:
            self._settings.transition_ms = int(value)
            self._controller.save_settings()
        page.section("Přechody")
        page.option("Plynulá změna při přepnutí profilu", "Týká se osvětlení počítače, LED pásek má přechod vlastní.",
                    self._combo([("0", "Vypnuto"), ("300", "Krátká"), ("800", "Střední"), ("1500", "Dlouhá")],
                                str(self._settings.transition_ms), transition, "Délka přechodu"))
        return page

    # -- profiles -----------------------------------------------------------------------------------------
    def _build_profiles(self, title: str) -> Page:
        page = Page(title)
        new, load, save = QPushButton("Nový profil"), QPushButton("Importovat…"), QPushButton("Exportovat…")
        new.setObjectName("primary")
        new.clicked.connect(lambda: self._edit_profile(None))
        load.clicked.connect(self._import)
        save.clicked.connect(self._export)
        page.box.addLayout(row(new, None, load, save))
        self._profile_box = QVBoxLayout()
        self._profile_box.setSpacing(6)
        page.box.addLayout(self._profile_box)
        self._controller.profiles_changed.connect(self._fill_profiles)
        self._fill_profiles()
        return page

    def _fill_profiles(self) -> None:
        clear_layout(self._profile_box)
        profiles = self._controller.profiles.profiles
        for index, profile in enumerate(profiles):
            icon = IconLabel(profile.icon)
            icon.set_color(visible_accent(profile.accent))
            up, down = IconButton("up", "Posunout nahoru"), IconButton("down", "Posunout dolů")
            up.setEnabled(index > 0)
            down.setEnabled(index < len(profiles) - 1)
            up.clicked.connect(lambda _c=False, p=profile.id: self._move_profile(p, -1))
            down.clicked.connect(lambda _c=False, p=profile.id: self._move_profile(p, 1))
            edit, delete = IconButton("edit", f"Upravit profil {profile.name}"), IconButton("trash", f"Smazat profil {profile.name}")
            edit.clicked.connect(lambda _c=False, p=profile: self._edit_profile(p))
            delete.clicked.connect(lambda _c=False, p=profile: self._delete_profile(p))
            card = Card()
            card.body.setContentsMargins(14, 6, 8, 6)
            card.body.addLayout(row(icon, label(profile.name), None, up, down, edit, delete, spacing=6))
            self._profile_box.addWidget(card)

    def edit_profile(self, profile_id: str | None = None) -> None:
        """Open the editor from outside; without an id it captures the current lighting."""
        self._edit_profile(self._controller.profiles.get(profile_id))

    def _edit_profile(self, profile) -> None:
        editor = ProfileEditor(self._controller, profile, self)
        if editor.exec():
            self._change_profiles(lambda: self._controller.profiles.upsert(editor.profile))

    def _move_profile(self, profile_id: str, offset: int) -> None:
        self._change_profiles(lambda: self._controller.profiles.move(profile_id, offset))

    def _delete_profile(self, profile) -> None:
        if ask(self, "Smazat profil?", f"Profil {profile.name} se trvale odstraní.", "Smazat profil"):
            self._change_profiles(lambda: self._controller.profiles.delete(profile.id))

    def _change_profiles(self, action: Callable[[], object]) -> None:
        try:
            action()
        except (ValueError, OSError) as error:
            notify(self, "Profily se nepodařilo změnit", str(error) if isinstance(error, ValueError) else "Soubor nelze zapsat.")
        self._controller.profiles_changed.emit()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importovat profily", "", "Profily LumiControl (*.json)")
        if path:
            self._change_profiles(lambda: self._controller.profiles.import_from(Path(path)))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Exportovat profily", "LumiControl-profily.json", "JSON (*.json)")
        if path:
            self._change_profiles(lambda: self._controller.profiles.export_to(Path(path)))

    # -- startup --------------------------------------------------------------------------------------------
    def _build_startup(self, title: str) -> Page:
        page = Page(title)
        self._autostart = Toggle("Spustit společně s Windows", self._settings.autostart)
        self._autostart.toggled.connect(self._set_autostart)
        page.option("Spustit společně s Windows", "Pro váš účet, bez práv správce. Světla se nastaví dřív, než se načte okno "
                    "aplikace.", self._autostart)
        self._autostart_info = label("", "muted", wrap=True)
        page.box.addWidget(self._autostart_info)
        self._show_autostart()
        self._switch(page, "Spustit minimalizovaně", "Po startu Windows zůstane jen ikona na hlavním panelu.", "start_minimized")
        page.section("Osvětlení po spuštění")
        self._policy_box = QVBoxLayout()
        self._policy_box.setSpacing(8)
        page.box.addLayout(self._policy_box)
        self._fill_policies()
        self._controller.profiles_changed.connect(self._fill_policies)
        page.box.addWidget(label("Barvu hned od zapnutí počítače zajistí jen uložení do paměti zařízení, najdete ho na stránce "
                                 "Počítač a OpenRGB. Do přihlášení aplikace neběží.", "muted", wrap=True))
        page.section("Uspání, zámek a vypnutí")
        self._switch(page, "Vypnout osvětlení při uspání", "", "off_on_sleep")
        self._switch(page, "Obnovit osvětlení po probuzení", "", "restore_after_wake")
        self._switch(page, "Vypnout osvětlení při vypnutí počítače", "Poslední nastavení zůstane uložené. Co svítí po vypnutí, "
                     "určuje také nastavení BIOSu.", "off_on_shutdown")
        self._switch(page, "Vypnout osvětlení při zamčení Windows", "", "off_on_lock")
        self._switch(page, "Obnovit osvětlení po odemčení", "", "restore_on_unlock")
        page.section("Kterých zařízení se vypínání týká")
        for group in Group:
            toggle = Toggle(f"Vypínat: {GROUP_NAMES[group]}", group.value in self._settings.blackout_groups)
            toggle.toggled.connect(lambda on, g=group: self._set_member("blackout_groups", g.value, on))
            page.option(GROUP_NAMES[group], "", toggle)
        return page

    def _fill_policies(self) -> None:
        clear_layout(self._policy_box)
        profiles = [(p.id, p.name) for p in self._controller.profiles.profiles]
        for group in Group:
            chosen = self._settings.startup_profile.get(group.value, "")
            picker = self._combo(profiles, chosen, lambda p, g=group: self._set_startup_profile(g, p), "Profil po spuštění")
            picker.setVisible(self._settings.startup_policy[group.value] == "profile")

            def changed(policy: str, g: Group = group, box: QComboBox = picker) -> None:
                self._settings.startup_policy = {**self._settings.startup_policy, g.value: policy}
                box.setVisible(policy == "profile")
                if policy == "profile" and box.currentData():
                    self._set_startup_profile(g, box.currentData())
                self._controller.save_settings()
            combo = self._combo(POLICIES, self._settings.startup_policy[group.value], changed, f"Po spuštění: {GROUP_NAMES[group]}")
            card = Card()
            card.body.addLayout(row(IconLabel(GROUP_ICONS[group]), label(GROUP_NAMES[group]), None, picker, combo))
            self._policy_box.addWidget(card)

    def _set_startup_profile(self, group: Group, profile_id: str) -> None:
        self._settings.startup_profile = {**self._settings.startup_profile, group.value: profile_id}
        self._controller.save_settings()

    def _show_autostart(self) -> None:
        """What really happened helps to tell a missing start from a hidden icon."""
        last = self._settings.last_autostart
        try:
            text = f"Naposledy ji Windows spustily {datetime.fromisoformat(last):%d. %m. %Y v %H:%M}."
        except ValueError:
            text = "Windows ji zatím samy nespustily."
        self._autostart_info.setText(f"{text} Spouští se odsud: {startup_manager.launch_command()[0]}")
        self._autostart_info.setVisible(self._settings.autostart)

    def _set_autostart(self, on: bool) -> None:
        try:
            startup_manager.enable() if on else startup_manager.disable()
        except (OSError, TimeoutError, ValueError) as error:
            self._autostart.show_value(not on)
            notify(self, "Nastavení se nezměnilo", f"Windows změnu spouštění odmítly ({type(error).__name__}).")
            return
        self._settings.autostart = on
        self._controller.save_settings()
        self._show_autostart()

    # -- automation -------------------------------------------------------------------------------------------
    def _build_automation(self, title: str) -> Page:
        page = Page(title)
        self._switch(page, "Přepínat profily podle času", "Profil se použije ve chvíli, kdy nastane zadaný čas.", "schedule_enabled")
        self._rule_box = QVBoxLayout()
        self._rule_box.setSpacing(6)
        page.box.addLayout(self._rule_box)
        add = QPushButton("Přidat čas")
        add.clicked.connect(self._add_rule)
        page.box.addLayout(row(add, None))
        self._fill_rules()
        self._controller.profiles_changed.connect(self._fill_rules)
        page.section("Klávesové zkratky")
        self._hotkey_note = label("", "muted", wrap=True)
        for action, text in HOTKEYS:
            edit = QKeySequenceEdit(QKeySequence(self._settings.hotkeys.get(action, "")))
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            edit.setFixedWidth(170)
            edit.setAccessibleName(text)
            edit.findChild(QLineEdit).setPlaceholderText("Stiskněte zkratku")
            edit.keySequenceChanged.connect(lambda seq, a=action: self._set_hotkey(a, seq))
            page.option(text, "", edit)
        page.box.addWidget(self._hotkey_note)
        return page

    def _fill_rules(self) -> None:
        clear_layout(self._rule_box)
        profiles = [(p.id, p.name) for p in self._controller.profiles.profiles]
        for index, rule in enumerate(self._settings.schedule):
            time = QTimeEdit(QTime.fromString(rule["time"], "HH:mm"))
            time.setDisplayFormat("HH:mm")
            time.setButtonSymbols(QTimeEdit.ButtonSymbols.NoButtons)
            time.timeChanged.connect(lambda t, i=index: self._set_rule(i, time=t.toString("HH:mm")))
            combo = self._combo(profiles, rule["profile"], lambda p, i=index: self._set_rule(i, profile=p), "Profil")
            remove = IconButton("trash", "Odebrat čas")
            remove.clicked.connect(lambda _c=False, i=index: self._remove_rule(i))
            card = Card()
            card.body.setContentsMargins(14, 6, 8, 6)
            card.body.addLayout(row(IconLabel("clock"), time, combo, None, remove))
            self._rule_box.addWidget(card)

    def _add_rule(self) -> None:
        profiles = self._controller.profiles.profiles
        if profiles:
            self._settings.schedule = [*self._settings.schedule, {"time": "20:00", "profile": profiles[0].id}]
            self._controller.save_settings()
            self._fill_rules()

    def _set_rule(self, index: int, **changes: str) -> None:
        rules = [dict(r) for r in self._settings.schedule]
        rules[index].update(changes)
        self._settings.schedule = rules
        self._controller.save_settings()

    def _remove_rule(self, index: int) -> None:
        self._settings.schedule = [r for i, r in enumerate(self._settings.schedule) if i != index]
        self._controller.save_settings()
        QTimer.singleShot(0, self._fill_rules)

    def _set_hotkey(self, action: str, sequence: QKeySequence) -> None:
        text = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        if text:
            try:
                parse_shortcut(text)
            except ValueError as error:
                self._hotkey_note.setText(f"{text}: {error}")
                return
        self._settings.hotkeys = {**self._settings.hotkeys, action: text}
        self._controller.save_settings()
        self._hotkey_note.setText("")
        self.hotkeys_changed.emit()

    def show_hotkey_failures(self, failed: list[str]) -> None:
        self._hotkey_note.setText("Tyto zkratky už používá jiný program: " + ", ".join(failed) if failed else "")

    # -- about ----------------------------------------------------------------------------------------------------
    def _build_about(self, title: str) -> Page:
        page = Page(title, "Světla ovládá jen v tomto počítači a v místní síti, neposílá žádnou telemetrii. "
                    "K internetu se připojí jen tehdy, když kliknete na kontrolu aktualizací.")
        self.updates = UpdateCard()
        self.updates.quit_requested.connect(self.quit_requested)
        page.box.addWidget(self.updates)
        self._timeline = label("", "muted", wrap=True)
        card = Card()
        card.body.addWidget(label("Jak rychle se po startu nastavila světla", "value"))
        card.body.addWidget(self._timeline)
        page.box.addWidget(card)
        return page

    def _fill_timeline(self) -> None:
        timeline = dict(self._controller.manager.timeline)
        self._timeline.setText("\n".join(
            f"{GROUP_NAMES[g]}: {start:.1f} s od spuštění aplikace, {boot:.0f} s od startu Windows".replace(".", ",")
            for g, (start, boot) in timeline.items()) or "Zatím se žádné osvětlení nenastavovalo.")

    # -- state ---------------------------------------------------------------------------------------------------------
    def _on_snapshot(self, snapshot: Snapshot) -> None:
        if not self.isVisible():
            return
        for (dot, text), group in ((self._openrgb_status, Group.PC), (self._tapo_status, Group.TAPO)):
            status = snapshot.status[group]
            dot.set_color(status_color(status.connection))
            names = ", ".join(d.name for d in status.devices)
            message = status.message or STATUS_TEXT[status.connection]
            text.setText(f"{message}: {names}" if status.connection is Connection.CONNECTED and names else message)
        for group, (slider, value) in self._levels.items():     # may have been changed in the panel
            slider.show_value((self._settings.tuning_of(group.value) or Tuning()).level)
            value.setText(f"{slider.value()} %")
        self._fill_timeline()
        key = tuple(d.key for d in self._devices()) + tuple(d.zones for d in self._devices())
        if key != self._devices_key or self._usb is None:
            self._devices_key = key
            self._fill_devices()
            self._fill_compat()
