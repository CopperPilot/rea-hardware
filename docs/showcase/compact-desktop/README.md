# Compact desktop system (run i8, pipeline v26)

> Build a compact all-in-one desktop computer like the one in these photos, with its keyboard and mouse.
It should boot a full desktop OS, so use a Raspberry Pi Compute Module 5 as the brain.


> **Status (honest):** two of three modules pass every v26 gate, and the system judge scored 7/10. The **computer
> fails** on one open design-review P0: its CM5 USB flashing path runs through a hub. A later owner review found a
> defect the v26 gates missed: the **keyboard's keyswitches sit on 12 mm tactile-button footprints**. v27's
> `sourcing.bom` fails that, so the keyboard's PASS does not hold under v27. Both are logged in `EXPERIMENTS.md`.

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

- Pipeline v26, label `i8-v26`, agent `copper-pilot`, status **fail**, wall clock **347.7 min**, zero human messages.
  - scope: 7.6 min, 1 agent turns, verdict PASS
  - judge: 4.3 min, 1 agent turns, verdict ?
  - final: 0.0 min, 0 agent turns, verdict FAIL
- Independent fidelity judge: **7/10** (form 7); top differences: The computer's lower chin section below the front bezel overhang is taller (~21% of total height vs ~13% in the reference) and flush with the full 244 mm side width rather than slightly inset as a lower pedestal.; The computer's top carry handle recess is modeled as a rectangular pocket cut into a flat top surface instead of a stepped upper bridge trough between raised left and right side shoulders.; The under-chin brightness dial is oriented with its rotation axis pointing forward inside a wide rectangular slot exposing the front-chin sub-board PCB, rather than protruding edge-on as a horizontal thumbwheel under the chin overhang.

## Modules

| Module | Verdict | Judge | Gates | Render |
|---|---|---|---|---|
| **Compact all-in-one CM5 desktop computer** (`computer`, build) | FAIL | 7 | {'PASS': 26, 'WARN': 1, 'FAIL': 1, 'ERROR': 0, 'SKIP': 0} | ![computer](modules/computer-render-iso.jpg) |
| **Compact 58-key mechanical desktop keyboard** (`keyboard`, build) | PASS | 9 | {'PASS': 27, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![keyboard](modules/keyboard-render-iso.jpg) |
| **Single-button optical desktop mouse** (`mouse`, build) | PASS | 8 | {'PASS': 28, 'WARN': 0, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![mouse](modules/mouse-render-iso.jpg) |
| **65 W USB-C PD desktop power adapter** (`psu`, purchased) | n/a |  |  |  |

**Actuators per module** (checked against the KiCad 3D model of each part):

*Compact all-in-one CM5 desktop computer*

![](modules/computer-render-actuators.jpg)

*Compact 58-key mechanical desktop keyboard*

![](modules/keyboard-render-actuators.jpg)

*Single-button optical desktop mouse*

![](modules/mouse-render-actuators.jpg)


## Power and cables

- Source: External certified 65 W USB-C PD wall/desk adapter (purchased) supplying 15 V / 3 A into the computer rear USB-C PD sink port; computer regulates 5 V / 5 A for the CM5, display, and downstream 5 V USB VBUS feeding the wired keyboard and mouse
- VBUS_PD_15V: 15.0 V up to 3.0 A, psu -> computer
- SYS_5V: 5.0 V up to 5.0 A, computer -> computer
- SYS_3V3: 3.3 V up to 1.0 A, computer -> computer
- USB_KB_5V: 5.0 V up to 0.5 A, computer -> keyboard
- USB_MOUSE_5V: 5.0 V up to 0.2 A, computer -> mouse
- Cable `power_cable`: USB-C PD power cable, psu -> computer, 1.2 m
- Cable `keyboard_cable`: USB-C to USB-C keyboard cable, keyboard -> computer, 1.0 m
- Cable `mouse_cable`: USB-C to USB-C mouse cable, mouse -> computer, 1.0 m
