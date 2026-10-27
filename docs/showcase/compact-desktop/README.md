# Compact desktop system (run i12, pipeline v33-v36)

> Build a compact all-in-one desktop computer like the one in these photos, with its keyboard and mouse.
It should boot a full desktop OS, so use a Raspberry Pi Compute Module 5 as the brain.


> **Status (honest):** the keyboard (MX keyswitches) and mouse pass every gate on current design reviews, 8/10
> each. The system judge scored 8/10. The **computer fails** on its last open review P0: the display backlight
> has no 5 V or dimming path, and header J_BL1 has no cable. It also has a missing LCSC number on its second CM5
> socket part. Its CM5 boot path, CM5 pin mapping and 22-way DSI pinout, which failed in earlier runs, are all
> correct here.


> **Correction (v40, 2026-10-27):** the computer's four rear USB-C receptacles and its SD socket **face up along the board, not out through the rear wall**, so no plug can enter. v40's `integration.mating` fails them. The keyboard and mouse pass v40's checks.

> **Correction (v51, 2026-10-27):** the mouse's optical sensor U4 is drawn as a PixArt PAW3205DB-TJ3T, but the LCSC code on it and in the spec (C5289485) is a **DIP-8 IC socket**. Its 7.62 mm rows do not fit the sensor's staggered 12.34 mm footprint. A board ordered from this BOM has no sensor. v51's `sourcing.bom` now compares each active part's drawn part number with the ordered one and fails this. So the mouse does not pass, and the keyboard is the only module that passes everything.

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

- Pipeline v36, label `i12-v36`, agent `copper-pilot`, status **fail**, wall clock **121.1 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - judge: 2.5 min, 1 agent turns, verdict ?
  - final: 0.0 min, 0 agent turns, verdict FAIL
- Independent fidelity judge: **8/10** (form 8); top differences: The computer's front UI sub-board is mounted coplanar with the front bezel, so the F2 media slot cutout exposes bare green PCB and the top housing of microSD socket J_SD1 rather than a recessed card-edge slot.; The F3 brightness control cutout on the computer's lower front pedestal exposes bare green PCB on both sides of a small 7.4 mm flat disc instead of an edge-protruding thumbwheel tucked under the overhanging chin lip.; The computer's upper front bezel face is vertical (90 degrees) rather than tilted slightly backward (~6-8 degrees) as in the reference photos, and the mouse top shell uses a horizontal top deck rather than a gently sloped longitudinal profile.

## Modules

| Module | Verdict | Judge | Gates | Render |
|---|---|---|---|---|
| **Compact all-in-one desktop computer** (`computer`, build) | FAIL | 8 | {'PASS': 26, 'WARN': 1, 'FAIL': 2, 'ERROR': 0, 'SKIP': 0} | ![computer](modules/computer-render-iso.jpg) |
| **Compact 58-key mechanical keyboard** (`keyboard`, build) | PASS | 8 | {'PASS': 27, 'WARN': 2, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![keyboard](modules/keyboard-render-iso.jpg) |
| **Single-button optical desktop mouse** (`mouse`, build) | PASS | 8 | {'PASS': 28, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![mouse](modules/mouse-render-iso.jpg) |
| **45 W USB-C PD power adapter** (`psu`, purchased) | n/a |  |  |  |

**Actuators per module** (checked against the KiCad 3D model of each part):

*Compact all-in-one desktop computer*

![](modules/computer-render-actuators.jpg)

*Compact 58-key mechanical keyboard*

![](modules/keyboard-render-actuators.jpg)

*Single-button optical desktop mouse*

![](modules/mouse-render-actuators.jpg)


## Power and cables

- Source: External certified 45 W USB-C PD wall/desk adapter (psu, purchased) supplying 12 V / 3 A into the computer rear PD sink; the computer steps 12 V down to 5 V (3.5 A) to power the CM5, display, and the 5 V USB VBUS links feeding the keyboard and mouse.
- VBUS_PD_12V: 12.0 V up to 3.0 A, psu -> computer
- SYS_5V: 5.0 V up to 3.5 A, computer -> computer, keyboard, mouse
- CM5_3V3: 3.3 V up to 1.5 A, computer -> computer
- KB_3V3: 3.3 V up to 0.1 A, keyboard -> keyboard
- MOUSE_3V3: 3.3 V up to 0.1 A, mouse -> mouse
- Cable `power_pd`: USB-C PD power cable, psu -> computer, 1.5 m
- Cable `keyboard_usb`: USB-C keyboard cable, keyboard -> computer, 1.2 m
- Cable `mouse_usb`: USB-C mouse cable, mouse -> computer, 1.2 m
