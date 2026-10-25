# Rugged smartwatch (run i9, pipeline v24)

> Build a rugged smartwatch like the one in these photos. It should fit the same standard watch bands, have
the same buttons, crown and display size, and track heart rate.

Decisions already made:
- Bands: a bought standard 49 mm ocean-style band (model it from the listing drawing, without logos); our case
  provides lug channels that fit its connector bars, and the band slides sideways into them.
- Charging like the reference: from the back (charging contacts for a bought magnetic charging cable). No port
  or opening on the sides other than what the photos show.
- Crown: a small side-mounted rotary encoder whose shaft points out through a sealed bore in the case wall; the
  crown is a cap pressed onto that shaft. The side button and the action button press side-actuated switches at
  the board edge through plungers.
- Display: the same size as the reference, about 1.9 inch diagonal, nearly edge to edge with a thin bezel.

## Inputs

![front](inputs/front.jpg) ![front_side](inputs/front_side.jpg) ![rear](inputs/rear.jpg)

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

| Left side | Right side | Inside (shells hidden, every cable) | Inside from below |
|---|---|---|---|
| ![](render-left.jpg) | ![](render-right.jpg) | ![](render-inside.jpg) | ![](render-inside-under.jpg) |

**Actuators** (each button / crown / window next to the part it works, checked against the KiCad 3D model of that part):

![](render-actuators.jpg)

## Run

- Pipeline v24, label `i9-v24`, agent `copper-pilot`, status **pass**, wall clock **226.9 min**, zero human messages.
  - scope: 20.0 min, 1 agent turns, verdict PASS
  - electrical: 202.0 min, 13 agent turns, verdict PASS
  - mechanical: 34.8 min, 1 agent turns, verdict PASS
  - integration: 0.1 min, 0 agent turns, verdict PASS
  - package: 0.6 min, 0 agent turns, verdict ?
  - judge: 3.5 min, 1 agent turns, verdict PASS
  - final: 0.6 min, 0 agent turns, verdict PASS
- Gates: **PASS** {'PASS': 25, 'WARN': 3, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: Left case wall features a raised rectangular guard boss around the orange action button rather than the flush curved side wall with speaker perforations shown in the reference photos.; Rear case back uses a stepped rounded-square dome with a discrete lower cutout for the 2-pin pogo charging receptacle instead of a smooth circular ceramic dome with flush concentric charging rings and corner fasteners.; Front view shows narrow gaps along the left and right inner edges of the display window where the edges of the internal switches and orange button cap are slightly visible.

## Design summary

- 49 mm titanium-style rugged smartwatch with 1.91-inch IPS TFT display, side rotary encoder crown, side and action buttons, rear optical heart-rate sensor, rear magnetic charging contacts, and slide-in 49 mm elastomer band
- MCU: ESP32-C3-WROOM-02-N4 (LCSC C2934560)
- Power: 5 V rear magnetic charging contacts (J1) -> PPTC/TVS/PMOS input protection (F1, D2, R14, Q3, D3) -> MCP73832T-2ACI/OT 100 mA LiPo charger (U3) + 3.7 V 250 mAh LiPo battery (J3) + AO3401A/1N5819WS load-sharing path (Q2, D1) -> XC6220B331MR-G 3.3 V 1 A LDO (U4) -> TPS7A0218DBVR 1.8 V 200 mA LDO (U5)
- Board: 34.0 x 39.0 mm, 2 layers, jlcpcb
- Envelope: 44.0 x 49.0 x 14.4 mm
- Decision: MCU and wireless architecture + RAM sizing? -> ESP32-C3-WROOM-02-N4 (160 MHz RISC-V, 400 KB SRAM, 4 MB Flash, BLE 5.0) + 32.768 kHz RTC crystal Y1 (Q13FC13500004, C12=C13=22 pF C0G) + TCA9534PWR I2C GPIO expander U7 + TPS3421EGDRYR dual-button reset supervisor U6
- Decision: Power path and current budget? -> 5 V rear magnetic contacts (J1) -> 750 mA PPTC (F1 BSMD0603-075-12V) + TVS (D2) + 0.22R damping (R14) -> VBUS_DAMP feeding (1) AO3407A reverse-blocking PMOS Q3 (+/-20 V V_GS, with 10 V Gate-Source Zener D5 BZT52C10S and 10k gate resistor R21) to +5V (TVS D3, 100k bleed R29, MCP73832T-2ACI/OT 100 mA charger U3 + C1, and PMEG2010EAZ Schottky D1 to +VSYS) and (2) PMEG2010EAZ blocking diode D6 to Q2_GATE (isolating AO3401A load-sharing PMOS Q2 Gate, 100k pull-down R13, and 4.7k/10k VBUS_DET divider R25/R26) -> XC6220B331MR-G 3.3 V 1 A LDO (U4, with 22 uF local bulk cap C11 at U1.1) -> TPS7A0218DBVR 1.8 V 25 nA LDO (U5, CE tied to +3V3)
- Decision: Internal Z-stackup arrangement? -> PCB near rear face (Z = 0.0..1.6 mm, rear face at Z = -3.0 mm), LiPo battery above PCB (Z = 5.1..7.9 mm), display panel at front (Z = 8.2..10.1 mm)
