# Rugged smartwatch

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
- Display: the same size as the reference, about 1.9 inch diagonal. The flat cover glass covers almost the whole
  front inside a thin raised metal rim (about 1.5-2 mm of case showing), with a printed black border round the
  active area. It is bonded onto a ledge in the case (adhesive).
- Buttons: the side button and the action button are pushed in from outside and clip in (snap fingers or a bought
  E-clip), so they cannot be pulled back out. The crown cap presses onto the encoder shaft through a sealed bore.
- Profile: match the reference's side profile, with a lower case side and a domed sensor back rather than a
  straight-sided box. Use low-profile parts so the real stack fits.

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

## Owner feedback on run i9, and where run i10 stands

Each line is measured by a gate on this build. Run i10 was also re-checked with the later v47 gates: 32 pass,
3 warn, 0 fail.

| Owner feedback on i9 | i9 | i10 |
|---|---|---|
| Bezels too thick | 4.55 mm | **1.8 mm** (`fidelity.dims`). The glass covers the front inside a thin rim. |
| Watch too thick / boxy | Edge 10.8 mm, centre 14.35 mm | Edge **9.6 mm**, centre **14.2 mm**. Overall 44.9 x 49.0 x 14.4 mm. |
| Buttons held by nothing | No barb, clip or glue | Clip in from outside with **0.3 mm snap barbs** behind the inner wall (`integration.retention`). |
| How the glass is held | Undeclared | Bonded on a perimeter PSA gasket: **315 mm2** bond on a 1.5 mm ledge (`integration.retention`). The display is bonded to its own shelf. |
| ESP32 antenna mid-board | 8.5 mm inside the edge | At the board edge, with a clear keep-out (`board.antenna`). |
| Crown encoder was a box | 12-face placeholder on another part's footprint | Real **GT-EVA01AA-L1** (LCSC C17702124): EasyEDA symbol, footprint and 3D model. The crown is pressed onto its rotor (`kicad.parts`, `integration.actuators`). |
| All parts real LCSC parts | Several placeholders | 50 parts, 26 LCSC codes, **0 wrong footprints, 0 placeholder models** (`kicad.parts`). |

**What the gates did not catch in this run.** The judge's first render showed the crown and both side buttons
pressing the flat walls of their switches. The v43 actuator gate trusted the axis the agent declared, so it passed.
The judge sent the switches back twice before they were fixed:
- side-actuated B3U-3100P switches with their actuators facing the buttons;
- an encoder with its rotor on the crown axis.

Pipeline v46/v47 now measures this on the 3D models.

**Open (not fixed in this run).** The design review ended with 0 P0 and 6 P1 findings. They are warnings, not
gates. They include:
- the TPS63031 PS/SYNC pin is tied high, which disables power-save mode and drains the 260 mAh cell in sleep;
- a unidirectional TVS ahead of the reverse-polarity MOSFET would conduct on a reversed supply;
- there is no ESD protection on the exterior metal buttons and crown;
- the action button is on the IO0 boot strap with no reset path in the sealed case.

A real build should fix these first.

## Run

- Pipeline v43, label `i10-v43`, agent `copper-pilot`, status **pass**, wall clock **341.1 min**, zero human messages.
  - scope: 38.1 min, 1 agent turns, verdict PASS
  - electrical: 205.1 min, 9 agent turns, verdict PASS
  - mechanical: 51.6 min, 3 agent turns, verdict PASS
  - integration: 1.0 min, 0 agent turns, verdict PASS
  - package: 1.4 min, 0 agent turns, verdict ?
  - judge: 93.4 min, 3 agent turns, verdict PASS
  - final: 2.1 min, 0 agent turns, verdict PASS
- Gates: **PASS** {'PASS': 32, 'WARN': 3, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: The left side wall and crown guard omit the small speaker grille perforations, microphone holes, and rear band-release buttons seen on the reference enclosure.; The rear dome adds a small rectangular cutout below the optical sensor window to expose the requested 2-pin magnetic charging contacts, whereas the reference uses seamless inductive charging.; The crown guard blend into the mid-frame and the outer edge scallops of the ocean band are slightly more geometric than the sculpted contours in the reference photos.

## Design summary

- 49 mm rugged smartwatch with 1.92-inch color display, rotary crown encoder, side and action buttons, rear optical heart-rate sensor, magnetic pogo charging contacts, and slide-in ocean-style band
- MCU: ESP32-S3-MINI-1-N8 (LCSC C2913206)
- Power: Rear 5 V magnetic charging contacts (J3) with 500 mA polyfuse (F1), PESD5V0S1UA unidirectional 5 V TVS (D2), and AO3401A reverse-polarity protection P-MOSFET (Q3), MCP73832T-2ACI/OT 1S LiPo charger with open-drain STAT (U3), AO3401A/PMEG3010CEH load-sharing power path with 2.2 kOhm gate pull-down (Q1, D1, R10), TPS63031DSKR 3.3 V buck-boost converter (U4, L1=2.2uH), and TPS7A0218DBVR 1.8 V 200 mA LDO (U5)
- Board: 34.0 x 40.0 mm, 2 layers, jlcpcb
- Envelope: 44.0 x 49.0 x 14.4 mm
- Decision: Single product or multi-module system? -> Single product (rea/spec.yaml) with one main 2-layer PCBA
- Decision: MCU and wireless architecture for workload and RAM budget? -> ESP32-S3-MINI-1-N8 (LCSC C2913206, dual-core 240 MHz LX7, 512 KB SRAM, 8 MB Flash, BLE 5.0)
- Decision: Power path and voltage limit verification across all hops? -> 5 V rear pogo contacts (J3) -> BSMD0603-050-12V 500 mA polyfuse (F1) -> PESD5V0S1UA unidirectional 5 V TVS (D2) -> AO3401A P-MOSFET reverse-polarity block (Q3) -> MCP73832T-2ACI/OT 4.2 V charger with open-drain STAT (U3, R1=5.1k for 196 mA, R12=10k pull-up to 3.3 V on IO26) -> 260 mAh 1S LiPo (J2, 3.0-4.2 V) -> AO3401A/PMEG3010CEH load-sharing switch with 2.2 kOhm gate pull-down (Q1, D1, R10) -> TPS63031DSKR 3.3 V buck-boost converter (U4, L1=2.2uH WPN201610H2R2MT, C13=10uF VIN, C6=100nF VINA) -> TPS7A0218DBVR 1.8 V 200 mA LDO (U5)
- Decision: Display backlight driver path? -> 3.3 V rail through 27 Ohm current-limiting resistor (R11) to display LEDA (J1.1), with LEDK (J1.2) switched to GND by AO3400A N-MOSFET (Q2) driven by ESP32-S3 PWM pin IO17 (10 kOhm gate pull-down R9), freeing IO15/IO16 for the 32.768 kHz RTC crystal (Y1, C14, C15)
- Decision: Processor firmware flashing path without adding an external USB port? -> Action button SW3 pulls boot strapping pin IO0 low at reset; 8 on-board 1.0 mm SMD test pads (TP1-TP8 on B.Cu) expose native USB D-/D+ (IO19/IO20), UART0 (TXD0/RXD0), MCU_EN, BOOT_IO0, +3V3, and GND for factory pogo-jig flashing, plus BLE OTA in field
- Decision: Low-profile rotary encoder selection for the side crown? -> G-Switch GT-EVA01AA-L1 (LCSC C17702124, 4.8 x 3.9 x 3.5 mm vertical-welding SMD incremental encoder with push switch)
