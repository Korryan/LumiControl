# Hardware support report

Prepared from public documentation and source code on 2026-12-29. **Nothing below has been physically tested**, because
the target PC was not available. Column meaning:

- **Documented** - stated in official documentation or visible in the OpenRGB source code.
- **Detected** - to be filled in from *Zařízení a kompatibilita* on the target PC.
- **Tested** - to be filled in after the manual test.

| Device | Status | Documented | Detected | Tested |
|---|---|---|---|---|
| ASUS PRIME B660M-A WIFI D4 (Aura USB) | Expected full, unverified | Colour, effects, save to device | - | - |
| 5 ARGB fans on motherboard headers | Expected full, unverified | Controlled as zones of the motherboard | - | - |
| Kingston Fury DDR4 | Expected full, unverified | Colour and brightness; **no** save support | - | - |
| ASUS GeForce RTX 3060 Ti | Depends on exact model | TUF, KO and ROG Strix variants are listed; other variants are not in the lists reviewed | - | - |
| Tapo L900 | Depends on firmware | Listed by python-kasa, but the target strip reported unsupported encryption (newer TPAP firmware); see README | - | - |
| Rapture X-RAY (RPT-GEKC10RB) | **Manual only** | No PC software or API found | - | - |
| Rapture Anaconda (RPT-GMDA3325RB) | **Manual only** | Vendor software exists; no documented API found | - | - |

## Motherboard and ARGB fans

- OpenRGB maps the ASUS USB controller `0B05:19AF` to its mainboard driver. That this board uses this exact ID still has
  to be confirmed on the PC.
- The driver sets the manual-save flag on every mode except *Direct*. LumiControl stores *Static* with one colour.
- The driver's separate "shutdown effect" is only written for onboard LEDs, not for addressable headers.
- Without an LED count in OpenRGB the fans stay invisible to every SDK client.

## RAM

The Kingston Fury driver has no save support and its Static mode defaults to red. The RAM will therefore show its own
default effect from power-on until OpenRGB starts. OpenRGB needs PawnIO and administrator rights (or its own service)
for SMBus devices.

## Graphics card

OpenRGB identifies the card by its PCI subsystem ID. Cards driven by the ENE controller can save only when the option
`enable_save` is present in OpenRGB's own ENE settings; it is off by default and LumiControl does not change it. Some
RTX 3060 Ti models have no RGB at all.

## Rapture X-RAY and Rapture Anaconda

| Question | Result |
|---|---|
| OpenRGB support | None found by web search. The interactive OpenRGB device list could not be read automatically. |
| USB VID/PID | Not published. Needed from the target PC. |
| Rebrand of a supported device | Unknown until the VID/PID is known; not assumed from appearance. |
| Official API, SDK, command line | None found |
| Maintained open-source library | None found |
| Windows Dynamic Lighting | Not mentioned anywhere; can be checked in Windows Settings → Personalisation → Dynamic Lighting |
| Onboard profile storage | Not mentioned in the sources reviewed |

LumiControl sends no experimental HID commands, so both groups stay unavailable in the panel. If OpenRGB or Dynamic
Lighting ever reports them, they appear automatically.

**Keyboard, manual setup** (from the user manual): `FN`+`1` to `FN`+`9` select the effect, `FN`+`PgUp`/`PgDn` change
brightness, `FN`+arrows change colour, direction and speed. Whether it survives power loss must be tried.

**Mouse, manual setup**: use the Anaconda software from the official Alza page "Rapture software". Afterwards unplug the
mouse and plug it in again to see whether the setting is stored in the mouse.

## Windows Dynamic Lighting

Windows allows background control only for applications with package identity (MSIX). This build has none, so its
adapter works only while a LumiControl window is active. It is off by default and reported as partial support.

## Sources

- OpenRGB source: `AsusAuraUSBControllerDetect.cpp`, `RGBController_AsusAuraMainboard.cpp`,
  `RGBController_KingstonFuryDRAM.cpp`, `RGBController_ENESMBus.cpp`, `ENESMBusControllerDetect.cpp`
  (https://gitlab.com/CalcProgrammer1/OpenRGB)
- https://gitlab.com/CalcProgrammer1/OpenRGB/-/raw/master/Documentation/SMBusAccess.md
- https://pypi.org/project/python-kasa
- https://learn.microsoft.com/en-us/windows/uwp/devices-sensors/lighting-dynamic-lamparray
- https://www.manualslib.com/manual/2943107/Rapture-Rpt-Gekc10rb.html
