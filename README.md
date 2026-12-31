# LumiControl

A small Windows 11 tray application that controls PC RGB lighting (through OpenRGB) and a TP-Link Tapo L900 light strip
(through python-kasa) from one Quick Settings style panel. The user interface is in Czech. Everything runs locally: no
telemetry, no cloud service, no administrator rights. The only internet access is the update check, and only on click.

## Run it

| What | How |
|---|---|
| Packaged application | Start `LumiControl.exe` from the unpacked folder. |
| From source | `.\run.ps1` (needs Python 3.12) |
| With simulated devices | `.\run.ps1 -Mock` or `LumiControl.exe --mock`; the panel shows a **SIMULACE** badge |

- Left click on the tray icon opens the panel, right click opens the menu, middle click toggles all lights.
- Windows 11 hides new tray icons. Drag the bulb out of the `^` overflow area to keep it visible.
- The executable is not code-signed, so SmartScreen may warn on first start. Do not disable SmartScreen because of it.

## Updates

*O aplikaci* → **Zkontrolovat aktualizace** (also in the tray menu) asks GitHub for the latest release of this project,
downloads a newer one and installs it after a second click. Nothing is checked in the background. The download has to
match the SHA-256 published by GitHub, which does not protect against a compromised GitHub account. Only
`LumiControl.exe` and `_internal` are replaced; if that fails, the old version is put back. Version 1.2.3 and older have
to be updated by hand once.

## Set up OpenRGB

1. Use OpenRGB 1.0 or newer. For RAM and other SMBus devices it also needs the PawnIO driver and administrator rights (or
   its own system service); see the OpenRGB documentation.
2. In OpenRGB select the motherboard and set the number of LEDs of every ARGB header that has fans (**Resize**).
   LumiControl never resizes zones; a zone with 0 LEDs is reported in *Počítač a OpenRGB*.
3. Open the **SDK Server** tab and press **Start Server** (127.0.0.1, port 6742).
4. LumiControl connects by itself within a few seconds.
5. Do not run Armoury Crate / Aura Sync at the same time; two controllers would fight over the same LEDs.

## Connect the Tapo L900

1. Settings → *LED pásek Tapo* → **Vyhledat v síti**, or type the IP address shown in the Tapo mobile app.
2. **Přihlásit…** and enter the Tapo account. It is stored only in Windows Credential Manager and is never sent anywhere
   but to the strip.
3. If the login is refused although the password is right, check *Third-Party Compatibility* in the Tapo mobile app.
4. Newer strip firmware uses the TPAP protocol, which python-kasa 0.13.0 does not support
   ([issue](https://github.com/python-kasa/python-kasa/issues/1590)). LumiControl then reports a new security scheme. Turn
   *Third-Party Compatibility* off and on again with the phone on the same Wi-Fi. This helps on some firmware versions only.
4. Reserve a fixed IP address for the strip in the router.

## Lights right after power-on

See [docs/STARTUP.md](docs/STARTUP.md). Short version: no Windows program can act before Windows runs, so the colour has
to be stored in the hardware. For the ASUS controller use *Počítač a OpenRGB* → **Uložit nastavení do paměti zařízení**.

## Build

```powershell
.\build.ps1
```

Creates `.venv`, installs the pinned dependencies, runs the tests and writes `dist\LumiControl\LumiControl.exe`.
Use `-Python C:\path\python.exe` if the `py` launcher is missing. Keep the project in a short path such as
`C:\dev\LumiControl`; Qt file names can exceed the 260 character limit in deep folders.

## Behaviour worth knowing

- **Linked** (chain icon) means the group receives every *future* global change. Changing the global brightness keeps
  individual colours. Linking again copies the current global colour and brightness.
- Changes made in the Tapo mobile app are adopted, not overwritten.
- Effects: *Přechod barev* (cycle), *Vlna* (wave), *Dýchání* (breathe) and *Třpyt* (twinkle), for everything or per group.
  They run in LumiControl, so they stop when it is closed. The Tapo strip gets the whole effect once and blends the
  colours by itself, so it goes on after LumiControl is closed. Only devices with OpenRGB's *Direct* mode are animated by the computer. Others store every
  change, so they get one write after you stop adjusting and use
  their own built-in effect. If it has no room for all chosen colours, they are shown side by side, still, from
  left to right; devices without single LED control use the first ones. Without any suitable effect they show a static
  colour. A rainbow runs only when no colours are chosen. No effect reacts to typing: LumiControl never reads keys.
- Profiles store colour, brightness, link, effect and the colours of single devices. *Uložit současné nastavení* in the panel
  saves the current look. Exported files leave out the colours of single devices, because their keys contain serial numbers.
- While an effect runs, the strip can be switched off and on in the Tapo app; a colour chosen there stays until
  the next change in LumiControl.
- Tuning: expand a group in the panel, pick the whole group, a device or a zone (e.g. a fan header) and set *Světlost*
  (black - white) and *Jas*. It is applied on top of the shared colour and brightness and is not part of profiles.
  On an LED, moving towards black has the same effect as lowering the brightness.
- `Direct` mode is used for live control. Brightness is computed from the unscaled base colour every time.
- After sleep, lock or shutdown blackout the intended state is still stored, so it can be restored.
- Data: `%LOCALAPPDATA%\LumiControl\` (`settings.json`, `profiles.json`, `state.json`, optional rotating log).

## Architecture

```
main.py -> app.py -> Core thread (asyncio, no Qt)            -> UI thread (Qt)
                     LightingManager: desired state              tray, quick panel, settings
                     AdapterRuntime per integration:             reads snapshots, posts commands
                       reconnect, coalescing, rate limit
                       OpenRGB | Dynamic Lighting | Tapo | Mock
```

The core starts before Qt is imported, so lights do not wait for the interface. It is a thread and not a service on
purpose; the reasons are in [docs/STARTUP.md](docs/STARTUP.md).

## Dependencies and risks

| Package | Purpose | Risk to know about |
|---|---|---|
| PySide6-Essentials | GUI, tray | Large but official Qt build (LGPL) |
| openrgb-python | OpenRGB SDK client | Community project; the SDK protocol is unencrypted and unauthenticated, so keep it on 127.0.0.1 |
| python-kasa | Local Tapo protocol | Unofficial, reverse engineered; a TP-Link firmware update can break it |
| keyring, pywin32-ctypes | Windows Credential Manager | Any program running as the same user can read the entry |
| winrt-* | Windows Dynamic Lighting | Used only when enabled |
| aiohttp, cryptography and others | Required by python-kasa | Keep updated for security fixes |
| PyInstaller, pytest (development) | Packaging, tests | Unsigned executables may trigger antivirus heuristics |

Versions are pinned in `requirements.txt`; review and raise them from time to time.

## Known limitations

See [HARDWARE_SUPPORT.md](HARDWARE_SUPPORT.md). No physical device has been tested by the author of this build; use
[docs/HARDWARE_TEST_CHECKLIST.md](docs/HARDWARE_TEST_CHECKLIST.md).

## Troubleshooting

- `LumiControl.exe --self-check` writes `%LOCALAPPDATA%\LumiControl\self-check.txt` listing whether all bundled
  libraries load. It does not touch any device.
- Settings → *Obecné* → **Diagnostický protokol** turns on a rotating log. E-mails, passwords and MAC addresses are removed.

## License

Copyright (C) 2026 Korryan. LumiControl is free software under the [GNU General Public License, version 3](LICENSE), and
comes without any warranty. It bundles python-kasa and openrgb-python (GPL-3) and Qt for Python (LGPL-3), which keep
their own licenses.
