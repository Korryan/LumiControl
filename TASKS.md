# LumiControl – tasks

Implementační plán (česky):

1. **Jádro nezávislé na GUI** běží ve vlastním vlákně s asyncio a startuje dřív než Qt, aby se světla nastavila co nejdřív.
2. **Adaptéry** (OpenRGB, Tapo, Windows Dynamic Lighting, mock) mají stejné rozhraní; výpadek jednoho neovlivní ostatní.
3. **UI** jen čte snímky stavu a posílá příkazy; nikdy nečeká na hardware.
4. **Osvětlení před startem Windows** řeší uložení režimu Static do řadiče ASUS Aura (na výslovný pokyn), ne vlastní služba.

Rizika kompatibility: viz `HARDWARE_SUPPORT.md`.

## Phase 1 – setup, architecture, mock, tray UI
- [x] Project layout, pinned requirements, run script
- [x] State model, settings, profiles, persistence
- [x] Mock devices with failure simulation
- [x] Tray icon, quick panel, settings window

## Phase 2 – OpenRGB
- [x] Connection, detection, zone selection, modes, off/restore, reconnect
- [x] Explicit save to device memory (verified flag only)

## Phase 3 – Tapo
- [x] Discovery, manual IP, login dialog, Credential Manager, polling

## Phase 4 – synchronization, calibration, profiles
- [x] Linked groups, coalescing, calibration, profile editor, import/export

## Phase 5 – tests, polish, packaging
- [x] Unit tests, UI screenshots review, PyInstaller one-folder build

## Phase 6 – optional features
- [x] Hotkeys, autostart, schedule, transitions, lock/sleep/shutdown behaviour
- [x] Startup settings per device, compatibility dashboard

Verified here: 124 automated tests, mock UI, packaged EXE against a test OpenRGB server.
Not verified here: any physical device, real Tapo login, logon task, sleep, lock and shutdown events.

## Needs the target PC
- [ ] Physical test according to `docs/HARDWARE_TEST_CHECKLIST.md`
- [ ] VID/PID of Rapture X-RAY and Rapture Anaconda
- [ ] Logon task or Run key, sleep, hibernation, lock and shutdown behaviour
