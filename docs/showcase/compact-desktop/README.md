# Compact desktop system (run i7, pipeline v23)

> Build a compact all-in-one desktop computer like the one in these photos, with its keyboard and mouse.
It should boot a full desktop OS, so use a Raspberry Pi Compute Module 5 as the brain.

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

- Pipeline v23, label `i7-v23`, agent `copper-pilot`, status **fail**, wall clock **477.9 min**, zero human messages.
  - scope: 5.1 min, 1 agent turns, verdict PASS
  - judge: 3.2 min, 1 agent turns, verdict ?
  - final: 0.0 min, 0 agent turns, verdict FAIL
- Independent fidelity judge: **8/10** (form 8); top differences: On the computer enclosure, the upper CRT housing tapers inward toward the rear (to 214 mm wide) while the lower pedestal skirt stays 238 mm wide for its full depth, creating an outward-stepping lower side ledge toward the back instead of a recessed pedestal base, and the front bezel face is strictly vertical rather than tilted slightly backward.; The purchased black 45 W USB-C PD power brick sits visibly on the desk to the left of the computer in the front and rear system renders, whereas the reference desktop photos show only the computer, keyboard, and mouse without an external power brick in frame.; The computer's lower-left brightness control rotates around a front-to-back (Z) shaft connected to the rear PCB, presenting the flat face of the wheel in the front slot rather than a horizontal-axis edge-rolling thumbwheel under the chin overhang.

## Modules

| Module | Verdict | Judge | Gates | Render |
|---|---|---|---|---|
| **Compact all-in-one desktop computer** (`computer`, build) | FAIL | 8 | {'PASS': 25, 'WARN': 2, 'FAIL': 1, 'ERROR': 0, 'SKIP': 0} | ![computer](modules/computer-render-iso.jpg) |
| **Compact 58-key mechanical keyboard** (`keyboard`, build) | PASS | 8 | {'PASS': 25, 'WARN': 3, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![keyboard](modules/keyboard-render-iso.jpg) |
| **Single-button optical desktop mouse** (`mouse`, build) | PASS | 9 | {'PASS': 26, 'WARN': 2, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![mouse](modules/mouse-render-iso.jpg) |
| **45 W USB-C PD power adapter** (`psu`, purchased) | n/a |  |  |  |

**Actuators per module** (checked against the KiCad 3D model of each part):

*Compact all-in-one desktop computer*

![](modules/computer-render-actuators.jpg)

*Compact 58-key mechanical keyboard*

![](modules/keyboard-render-actuators.jpg)

*Single-button optical desktop mouse*

![](modules/mouse-render-actuators.jpg)


## Power and cables

- Source: external certified 45 W USB-C PD wall adapter (purchased) into the computer rear PD input; computer supplies 5 V USB VBUS over cables to the keyboard and mouse
- VBUS_PD: 15.0 V up to 3.0 A, psu -> computer
- 5V_SYS: 5.0 V up to 5.0 A, computer -> computer, keyboard, mouse
- 3V3_CM5: 3.3 V up to 1.5 A, computer -> computer
- 3V3_KBD: 3.3 V up to 0.15 A, keyboard -> keyboard
- 3V3_MOUSE: 3.3 V up to 0.1 A, mouse -> mouse
- Cable `power`: USB-C PD power cable, psu -> computer, 1.2 m
- Cable `keyboard_usb`: Coiled beige USB-C to USB-C keyboard cable, keyboard -> computer, 0.8 m
- Cable `mouse_usb`: Beige USB-C to USB-C mouse cable, mouse -> computer, 0.9 m
