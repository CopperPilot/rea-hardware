# Compact desktop (system: computer, keyboard, mouse)

> Build a compact all-in-one desktop computer like the one in these photos, with its keyboard and mouse.
It should boot a full desktop OS, so use a Raspberry Pi Compute Module 5 as the brain.

> **Status: PASS.** All three modules and the system pass. Re-checked independently on copies with the v67
> gates, 0 failures:
>
> | Module | Pass | Warn | Judge |
> |---|---|---|---|
> | Computer | 33 | 6 | 8/10 |
> | Keyboard | 38 | 1 | 9/10 |
> | Mouse | 38 | 1 | 9/10 |
>
> This is the first full desktop pass.
>
> **Correction (v68, 29 Oct):** the newer v68 gates find two problems this run's gates did not check:
> - the CM5 is a 1,016-face stand-in box, not the real module model;
> - the front board dropped J_SD1's link to the SD opening, so the SD slot's fit was never verified.

## What this run fixed from earlier desktop showcases

| Earlier problem | i17 |
|---|---|
| Rear USB-C receptacles opened downwards (i15) or upwards (i12) on the board standing parallel to the rear wall | **Vertical (top-entry) USB-C** for power, keyboard, mouse and service. Each mouth faces out through its opening (`board.port_facing`, `integration.mating`; see the look-through renders in the computer module) |
| SD slot model turned 90° to fake its direction (caught by v56 in this run) | The SD socket's model is back at its library placement and the render shows its mouth at the opening. **Correction (v68):** the board agent had dropped the socket's link to the SD opening (`feature: F_SD_SLOT`), so no gate verified the SD slot's fit. v68's `board.user_ports` and `spec.locked` now fail that |
| Brightness wheel off its encoder's shaft (caught by v62 in this run) | The wheel is coaxial with the right-angle encoder's shaft |
| Mouse ordered a DIP-8 socket as its sensor (i12) | Part numbers drawn = ordered (`sourcing.bom`, v51) |

**Time:** about 30.6 h of wall clock, from 17:29 on 27 Oct to 00:06 on 29 Oct, across three pipeline versions (v47,
then resumes on v55 and v62). The computer's CM5 main board took most of it: several review rounds with capped fix
turns, plus one crash in the v46 blocker hand-off, fixed in v55. The keyboard and mouse took about 1.4 h and 2.4 h.

## Inputs

![front](inputs/front.jpg) ![three_quarter_dark](inputs/three_quarter_dark.jpg) ![three_quarter_light](inputs/three_quarter_light.jpg)

## Input vs build

![compare-front](compare-front.jpg)
![compare-iso](compare-iso.jpg)
![compare-rear](compare-rear.jpg)

## Build video

![build video](build-video.gif)

Full resolution: [build-video.mp4](build-video.mp4). Parts move in the assembly order and along the insertion paths that the collision gates verified.

| Front | Rear | Exploded |
|---|---|---|
| ![](render-front.jpg) | ![](render-rear.jpg) | ![](render-exploded.jpg) |

## Run

- Pipeline v62, label `i17-v62-resume`, agent `copper-pilot`, status **pass**, wall clock **726.4 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - judge: 2.1 min, 1 agent turns, verdict ?
  - final: 0.0 min, 0 agent turns, verdict PASS
- Independent fidelity judge: **8/10** (form 8); top differences: An external black 65 W USB-C PD power brick sits beside the desktop and connects to the rear USB-C PD port instead of an internal mains power supply.; The 8.0-inch 4:3 IPS LCD has a flat screen surface rather than the compound-curved glass bulb of the vintage CRT, and the rear panel replaces vintage DB/DIN/AC connectors with four USB-C ports and a recovery button.; The keyboard connects to the rear USB-C host port via a straight USB-C cable rather than a front-chin coiled RJ11 cord, and third-party brand logos are omitted.

## Modules

| Module | Verdict | Judge | Gates | Render |
|---|---|---|---|---|
| **Compact all-in-one desktop computer** (`desktop`, build) | PASS | 8 | {'PASS': 32, 'WARN': 5, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![desktop](modules/desktop-render-iso.jpg) |
| **Compact 58-key mechanical desktop keyboard** (`keyboard`, build) | PASS | 9 | {'PASS': 36, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![keyboard](modules/keyboard-render-iso.jpg) |
| **Single-button optical desktop mouse** (`mouse`, build) | PASS | 9 | {'PASS': 36, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![mouse](modules/mouse-render-iso.jpg) |
| **Certified 65 W USB-C PD desktop power adapter** (`psu`, purchased) | n/a |  |  |  |

**Actuators per module** (checked against the KiCad 3D model of each part):

*Compact all-in-one desktop computer*

![](modules/desktop-render-actuators.jpg)

*Compact 58-key mechanical desktop keyboard*

![](modules/keyboard-render-actuators.jpg)

*Single-button optical desktop mouse*

![](modules/mouse-render-actuators.jpg)


## Power and cables

- Source: External certified 65 W USB-C PD power adapter (purchased module psu) supplying 15 V / 3 A into the desktop unit; the desktop carrier board steps 15 V down to 5 V (5 A) for the CM5, display backlight driver, and downstream 5 V USB VBUS feeding the wired keyboard and mouse
- VBUS_PD_15V: 15.0 V up to 3.0 A, psu -> desktop
- SYS_5V: 5.0 V up to 5.0 A, desktop -> desktop, keyboard, mouse
- CM5_3V3: 3.3 V up to 1.5 A, desktop -> desktop
- LCD_BL: 12.0 V up to 0.35 A, desktop -> desktop
- Cable `pd_power_cable`: USB-C to USB-C 100W PD power cable, psu -> desktop, 1.2 m
- Cable `keyboard_usb_cable`: USB-C to USB-C coiled-style data and power cable, desktop -> keyboard, 0.9 m
- Cable `mouse_usb_cable`: USB-C to USB-C flexible mouse cable, desktop -> mouse, 1.0 m
