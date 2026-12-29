# Manual hardware test

Fill in on the target PC. Mark each line OK / FAIL and note what you saw.

## 1. Information to collect

- [ ] *Zařízení a kompatibilita* → **Kopírovat přehled** (contains VID/PID of keyboard and mouse, no serial numbers)
- [ ] Exact graphics card model
- [ ] OpenRGB version and whether its system service is installed

## 2. Basic control

- [ ] OpenRGB: motherboard, RAM and GPU are listed; every fan header has the right LED count
- [ ] Red, green and blue are really red, green and blue on every device
- [ ] Brightness 100 → 1 → 100 % returns to the original colour
- [ ] Off and on returns the same colour and brightness
- [ ] Quick dragging of the slider and colour wheel ends on the last value
- [ ] Fan speed did not change
- [ ] Strip: discovery, login, on/off, colour, brightness
- [ ] Change the strip in the mobile app; the panel shows it within the polling interval
- [ ] Unplug the strip for a minute; PC lights keep working and the strip reconnects
- [ ] Wrong password shows a message and is not retried
- [ ] Close OpenRGB, start it again; lights return without any action
- [ ] Second start of LumiControl only opens the panel
- [ ] Panel position: taskbar alignment, second monitor, 100 % and 150 % scaling

## 3. Store in the motherboard

- [ ] Save dim orange, unplug power for one minute, turn on
- [ ] Colour from power-on: ____  Any flash or rainbow: ____

## 4. Startup and shutdown

Read the times in *O aplikaci*; note LED behaviour before sign-in from a phone video.

| Scenario | Before Windows | At sign-in screen | PC set after (s) | Strip after (s) | Result |
|---|---|---|---|---|---|
| Cold boot after power removal | | | | | |
| Shutdown and start | | | | | |
| Restart | | | | | |
| Sleep and wake | | | | | |
| Hibernation | | | | | |
| Lock and unlock | | | | | |
| USB keyboard/mouse reconnected | | | | | |
| Network available late (router off at boot) | | | | | |
| OpenRGB not running at start, started later | | | | | |
| Strip without power at start | | | | | |

- [ ] With *Vypnout osvětlení při vypnutí počítače* on, the previous colour returns at next start
- [ ] The strip does not turn on by itself with the default setting
