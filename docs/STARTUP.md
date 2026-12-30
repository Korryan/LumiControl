# Lighting from power-on to desktop

| Phase | Who controls the LEDs | What can be done |
|---|---|---|
| Power-on, BIOS, Windows loading | Device firmware | Only settings stored in the device |
| Windows running, nobody signed in | OpenRGB 1.x system service, if installed | Its own profile |
| Signed in | LumiControl | Startup policy per device group |

## A. Store the colour in the motherboard (recommended first)

1. Set the wanted colour and brightness, for example dim orange.
2. *Počítač a OpenRGB* → motherboard → **Uložit nastavení do paměti zařízení** and confirm.
3. Shut down, unplug the PC for a minute, plug it in and turn it on.

The button is active only when OpenRGB reports save support. One colour is stored for all zones of the controller, and it
replaces whatever Armoury Crate stored. LumiControl never writes to device memory on its own.
For a dark start save while the group *Počítač* is switched off (black is stored).

## B. BIOS

ASUS manuals of this board family describe **Advanced → Onboard Devices Configuration → LED lighting** with separate
values for the working state and for sleep/hibernate/soft-off. The wording was found in the manual of the sibling board
PRIME B660M-A AC D4, so names may differ slightly.

- *Sleep, hibernate and soft off states*: choose **Aura Off** or **Stealth Mode** if the PC should stay dark when off.
- *Working state*: keep **All On** or **Aura Only**. **Aura Off** disables the RGB LEDs and **Stealth Mode** all LEDs.
  Software control would most likely stop working as well. This is not documented, so it is not recommended as a fix.

LumiControl never changes BIOS settings.

## C. Before sign-in

OpenRGB 1.0 introduced a Windows system service that runs the SDK server before sign-in with the rights it needs for RAM.
OpenRGB developers list known drawbacks: effects also show on the sign-in screen and profiles are not taken from the
user's folder. Using this service is still better than adding a second one:

- LumiControl does **not** install its own service. It would need administrator rights, would run in Session 0, could
  not read the Tapo login from the user's Credential Manager and would compete with the OpenRGB service.
- Never run both the service and another OpenRGB server on the same port.

How reliably the service finds the devices of this PC before sign-in has not been verified.

## D. After sign-in

- *Spustit společně s Windows* registers a Task Scheduler logon task with least privilege. If Windows refuses it, the
  `Run` registry key is used, which Windows starts later.
- Windows stores the full path. Every manual or automatic start of LumiControl checks it and registers the current folder
  if the application was moved. The settings page shows the path and the last automatic start.
- Right after sign-in the taskbar may refuse the tray icon and Qt does not retry, so LumiControl checks its icon for the
  first three minutes and adds it again if needed.
- The lighting core starts before the GUI libraries and tries OpenRGB every 0.5 s at first, slowing down to 10 s.
- Every device group is set as soon as it is available. PC lights never wait for Wi-Fi or the strip.
- Nothing is reset first: if *Direct* mode is already active it is not set again, which avoids a flash.
- Measured times are shown in *O aplikaci*.

## Defaults

| Group | Default after start |
|---|---|
| Počítač, Klávesnice, Myš | Restore last state (nothing happens until a state was set once) |
| LED pásek | Keep the current state, never turned on automatically |
