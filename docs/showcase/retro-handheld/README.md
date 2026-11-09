# Retro handheld (run i2)

> Build me a handheld retro game console like the one in these photos. It should run simple 2D games
and charge over USB-C.


> **Correction (v40, 2026-10-27):** this run passed every gate of its time (v5), but its USB-C receptacle is mounted **backwards** (mouth facing into the device). The v40 `integration.mating` gate, which probes the connector's 3D model from the case opening, fails it. It is kept as a record, not as a passing design.

## Inputs

![front](inputs/front.jpg) ![front_and_rear](inputs/front_and_rear.jpg) ![front_in_hand](inputs/front_in_hand.jpg) ![rear](inputs/rear.jpg)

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

- Pipeline v1, label `i2`, agent `copper-pilot`, status **pass**, wall clock **51.9 min**, zero human messages.
  - scope: 21.2 min, 1 agent turns, verdict PASS
  - electrical: 26.3 min, 1 agent turns, verdict PASS
  - mechanical: 11.4 min, 1 agent turns, verdict PASS
  - integration: 0.1 min, 0 agent turns, verdict PASS
  - package: 0.2 min, 0 agent turns, verdict ?
  - judge: 3.6 min, 1 agent turns, verdict PASS
  - final: 0.4 min, 0 agent turns, verdict PASS
- Gates: **INCOMPLETE** {'PASS': 16, 'WARN': 1, 'FAIL': 0, 'ERROR': 0, 'SKIP': 1}
- Independent fidelity judge: **8/10** (form 8); top differences: Display window cutout is smaller than the reference, leaving noticeably wider top and side bezels inside the front frame.; Top edge of the enclosure is flat and omits the sculpted shoulder buttons and raised center bridge visible on the reference silhouette.; Side edge button protrusions and bottom-left rear speaker slots present on the reference housing are omitted.

## Design summary

- Compact vertical 2D retro handheld game console with colour SPI TFT LCD, D-pad, 4 action buttons, Select/Start buttons, LiPo battery, and USB-C charging
- MCU: STM32G030K6T6 (LCSC C529331)
- Power: USB-C 5 V input with 5.1k CC pull-downs, TP4054 LiPo charger (LCSC C5381776), 1N5819WS Schottky power OR-ing, ME6211C33M5G-N 3.3 V LDO (LCSC C82942)
- Board: 56.0 x 75.5 mm, 2 layers, jlcpcb
- Envelope: 62.1 x 80.0 x 18.0 mm
- Decision: Exact product envelope dimensions? -> 62.1 x 80.0 x 18.0 mm with 3.0 mm corner radius
- Decision: MCU and display architecture? -> STM32G030K6T6 (LQFP-32, 0.8 mm pitch) driving an HS20HS072RX ST7789 4-wire SPI colour TFT LCD via a 12-pin 0.5 mm FPC connector (FH12-12S-0.5SH(55))
- Decision: USB-C receptacle placement and side? -> 6-pin SMD USB-C receptacle (USB4125-GF-A-0190) mounted on the bottom side of the PCB at (27.62, 71.50) mm
- Decision: Auxiliary rear/side features? -> Narrowed scope to the visible front controls (display, 4-way D-pad, X/Y/A/B, Select, Start) and requested bottom USB-C charging port
