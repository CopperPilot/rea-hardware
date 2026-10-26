# Compact desktop system (run i10, pipeline v28-v31)

> Build a compact all-in-one desktop computer like the one in these photos, with its keyboard and mouse.
It should boot a full desktop OS, so use a Raspberry Pi Compute Module 5 as the brain.


> **Status (honest):** the keyboard and mouse pass every gate on current design reviews (judge 8/10 and 9/10).
> The keyboard has MX keyswitches on MX footprints. The system gates pass, and the system judge scored 8/10. The
> **computer is not done**: its run reported PASS only because its final design review timed out, and a clean
> re-review found **3 open P0s**: the CM5 USB boot path, USB-C port ESD wiring, and a swapped MIPI DSI connector
> pinout. Details are in `EXPERIMENTS.md`.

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

- Pipeline v31, label `i10-v31`, agent `copper-pilot`, status **pass**, wall clock **335.3 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - judge: 3.0 min, 1 agent turns, verdict ?
  - final: 0.0 min, 0 agent turns, verdict PASS
- Independent fidelity judge: **8/10** (form 8); top differences: An external black 45 W USB-C PD power brick sits visibly to the left of the computer in the system renders rather than using an internal mains power supply.; The chin brightness control is a forward-protruding cylindrical knurled knob on the lower-left chin face rather than a recessed edge-exposed thumbwheel tucked under the front bezel overhang.; The keyboard keycaps sit on a horizontal PCB plane inside the sloped wedge top shell, leaving a small gap under the front key row where switch housings are slightly visible in the isometric view.

## Modules

| Module | Verdict | Judge | Gates | Render |
|---|---|---|---|---|
| **Compact all-in-one desktop computer** (`computer`, build) | reported PASS; **3 open review P0s** on re-review | 9 | {'PASS': 26, 'WARN': 3, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![computer](modules/computer-render-iso.jpg) |
| **Compact mechanical desktop keyboard** (`keyboard`, build) | PASS | 8 | {'PASS': 28, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![keyboard](modules/keyboard-render-iso.jpg) |
| **Single-button optical desktop mouse** (`mouse`, build) | PASS | 9 | {'PASS': 28, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0} | ![mouse](modules/mouse-render-iso.jpg) |
| **45 W USB-C PD power adapter** (`psu`, purchased) | n/a |  |  |  |

**Actuators per module** (checked against the KiCad 3D model of each part):

*Compact all-in-one desktop computer*

![](modules/computer-render-actuators.jpg)

*Compact mechanical desktop keyboard*

![](modules/keyboard-render-actuators.jpg)

*Single-button optical desktop mouse*

![](modules/mouse-render-actuators.jpg)


## Power and cables

- Source: external certified 45 W USB-C PD adapter (purchased) supplying 15 V DC to the computer; computer supplies 5 V USB VBUS to the keyboard and mouse
- VBUS_PD: 15.0 V up to 3.0 A, psu -> computer
- 5V_SYS: 5.0 V up to 5.0 A, computer -> computer, keyboard, mouse
- CM5_3V3: 3.3 V up to 1.5 A, computer -> computer
- KB_3V3: 3.3 V up to 0.2 A, keyboard -> keyboard
- MOUSE_3V3: 3.3 V up to 0.1 A, mouse -> mouse
- Cable `power_cable`: USB-C PD power cable, psu -> computer, 1.2 m
- Cable `keyboard_cable`: USB-C to USB-C coiled desktop cable, keyboard -> computer, 1.0 m
- Cable `mouse_cable`: USB-C to USB-C flexible mouse cord, mouse -> computer, 1.0 m
