# Compact tablet (RK3566 chip-down)

> Build a compact 8-inch-class Android tablet like the one in these photos: front, back and a teardown. The brand in
the photos must never appear in the design; the brand gate enforces this.

Study the photos closely, especially the teardown:
- **Battery:** one large flat pouch filling most of the interior.
- **Logic board:** a narrow strip along one long edge.
- **Speakers:** chambers at the top and bottom ends.
- **USB-C:** a small daughter board centred on the bottom edge.
- **Rear camera:** in the top corner of the back.
- **Display:** fills the front inside a thin, even border.

Match those placements, the display-to-bezel look, and the flat back with rounded edges.

**Rear (owner feedback on i1; measured on the reference's straight-on rear view).** i1's rear looked nothing like
the reference: 5.2 mm corners, a 39.5 x 9 mm slot for the camera, no flash and a plastic strip on the back. Match
these instead (rear view, from the top-left corner as seen from behind):
- **Corners:** 14 mm plan-view radius. The mainboard must not push the case corners in: radius or clip its corner
  so it fits inside the wall.
- **Camera:** one round raised lens ring, about 13.5 mm across and about 1 mm proud of the back, centred about
  14.8 mm from the top and 14.8 mm from the side edge. The thickness at the bump is about 10.4 mm; everywhere else
  it stays 9.4 mm.
- **Microphone:** a real rear microphone behind a round hole about 1 mm across, centred about 24.6 mm from the top,
  on the camera's centre line.
- **Flash:** a real LED flash, with its driver on the mainboard, behind a round window about 5.6 mm across, centred
  about 33 mm from the top on the same line.
- **Nothing else on the back.** No logo and no plastic strip. The Wi-Fi antenna's RF window is a thin plastic insert
  in the top edge wall, over the antenna, invisible from the back.

**Overall size.** About 134 x 198 mm (the reference is 132.6 x 195.3 mm) and about 9.4 mm thick. It is thicker than
the reference on purpose, because the display module below is 3.2 mm thick.

| Layer | Thickness |
|---|---|
| Cover glass with touch sensor | 1.1 mm |
| Display | 3.2 mm |
| Foam / clearance | 0.3 mm |
| Battery, with swell allowance | 3.8 mm |
| Back shell | 1.0 mm |

**Display (decided).** Sharp LQ084R1SX01, a bought part.
- 8.4-inch oxide TFT, 1600 x 2560.
- Active area 113.04 x 180.864 mm; module outline 117.04 x 191.164 x 3.2 mm.
- Built-in LED backlight with no driver, and no touch.
- Interface: MIPI-DSI with 2 channels x 4 data lanes.

Driving it from the board:
- Wire both RK3566 DSI ports to it, in dual-channel mode.
- Put the WLED boost backlight driver on the mainboard.
- Add a separate bonded touch sensor on the cover glass, with its own FPC to a touch controller over I2C + INT + RST.

The side bezels will come out near 10 mm; the module border is about 2 mm, so the enclosure walls set the look.

Record two risks in `decisions` as bring-up risks:
- 1600 x 2560 is about 11% above the RK3566's listed dual-DSI limit (2560 x 1440 @ 60), so the panel may need a
  reduced refresh rate.
- The RK3576 is the upgrade path.

If the panel's FPC pinout cannot be found, model the connector from the closest Sharp dual-DSI sibling (LQ101R1SX01)
and say so.

**Back shell (decided).** CNC aluminium (JLC CNC), about 1.0 mm walls, flat back with rounded edges.
- An RF window for the Wi-Fi antenna: a thin plastic insert in the top edge wall, not on the back.
- A 0.5 mm thermal pad from the SoC shield to a graphite sheet bonded to the aluminium back.

**Mainboard (the core of this build; it must be detailed).** Follow this rough spec.
- **Board:** about 28 x 125 mm, 8 layers, 0.8 mm finished, ENIG, built by JLCPCB.
  - 8 layers at 0.8 mm, via-in-pad (filled and capped) and impedance control are standard there.
  - Vias down to 0.15 mm drill / 0.25 mm pad; 3.5/3.5 mil trace/space (3 mil in BGA fan-outs).
- **Position:** along one long edge under the display, with the battery filling the rest.
- **Height limits:** top-side parts at most 1.2 mm, bottom-side at most 1.0 mm.
- **Mounting:** 4 x M1.4 screw holes.
- **Shielding:** solder-down shield frames over the SoC/RAM and over the PMIC.

**Compute.**
- **SoC:** Rockchip RK3566, chip-down; LCSC C2943786, with real symbol and footprint from its EasyEDA entry.
- **RAM:** one 4 GB LPDDR4X x32 package on the RK3566's DDR support list, within 15 mm of the SoC.
- **Storage:** 64 GB eMMC 5.1 (153-ball).
- **PMIC:** RK817 for every SoC rail plus charger, fuel gauge and audio codec. VDD_CPU on its own external buck
  (TCS4525 class), as in Rockchip's reference.

**Stackup, top to bottom.**

| Layer | Use |
|---|---|
| L1 | Fan-out, RF, short signals |
| L2 | Ground |
| L3 | LPDDR4X byte lanes |
| L4 | Power planes |
| L5 | Ground |
| L6 | LPDDR4X CA, MIPI, USB |
| L7 | Ground |
| L8 | Passives, connectors |

**Impedance targets.**

| Interface | Target |
|---|---|
| General signals, eMMC | 50 ohm |
| LPDDR4X DQ/CA | ~40 ohm single-ended, ~80 ohm differential (DQS, CK) |
| MIPI-DSI/CSI | 100 ohm differential |
| USB 2.0 | 90 ohm differential |
| Antenna feed | 50 ohm |

Declare these as `electrical.high_speed` groups, with length tolerances from the RK3566 Hardware Design Guide:
- every DDR byte lane;
- the CA group;
- DSI0, DSI1, the camera CSI and USB.

**Placement along the strip.**
- Antenna end: Wi-Fi/BT module with antenna feeds at the plastic window.
- Compute block: SoC, LPDDR4X and eMMC, shielded.
- Display and camera FPC connectors, where the flexes fold straight onto the panel and camera.
- Power block: PMIC, charger, inductors, a 3-pin battery connector (V+, NTC, GND).
- Bottom end: an FPC to the USB-C daughter board, a Class-D speaker amplifier, and the button flex.

**Connectors and test points.**
- 0.5 mm FPC for USB-C (USB 2.0, CC, VBUS); a 6-10 pin FPC for touch; a 24-30 pin camera connector.
- Test pads for UART debug, the maskrom pin and every power rail.

**USB-C daughter board** (about 12 x 25 mm).
- 5.1 k CC pull-downs for 5 V / 3 A sink.
- ESD on CC and D+/D-.
- FPC to the mainboard.

**Power.**
- A single 1S Li-Po, 18-25 Wh, with NTC and a protection board on the pack; a bought cell with a datasheet.
- Power budget: about 2.4 W typical, 6 W peak.

**Buttons.** Top button and volume buttons on a small flex.

**Audio.** Two micro-speakers at the top and bottom ends, in landscape stereo.

**Cameras.** One rear and one front camera module, both bought MIPI-CSI modules.

**Reference designs** (fetch and read; do not copy their files into the repo):
- Rockchip RK3566 Hardware Design Guide (DDR rules, power, the RK817 reference schematic).
- The open RK3566 + LPDDR4X tablet schematic at https://github.com/PuntoMaximo/VonVisionAI_hardware
  (`Hardware/Board.kicad_sch`).
- Open RK3566 boards (Radxa Zero 3, PineTab2, LCSC TaishanPi) for the SoC-to-LPDDR4X fan-out.

**Build order.**
1. Back shell.
2. Mainboard and USB-C board.
3. Battery.
4. Speakers, cameras and flexes.
5. Display.
6. Cover glass with touch, bonded last.

> **Status (honest): not passing.** It fails one gate, `review.design`, on 3 P0s from the main board's final
> datasheet review:
> 1. The camera FPC connectors J3/J4 have AVDD and VCM shifted one pin, which shorts 2.8 V to GND.
> 2. The added 3.3 V buck U12 has EN on always-on VSYS, so it breaks SoC/eMMC power sequencing.
> 3. I2S1 and the PDM microphone clock sit on RK3566 balls that cannot carry them.
>
> Every other gate passes, and the independent judge passed it. The pin-function errors recur: 5 P0s in round 1
> were pinmux, and they still appear in the final round. An RK3566 ball-function reference and gate is the next
> fix.
>
> **Also open: the Wi-Fi antenna.** It sits on the mainboard about 24 mm below and 20 mm beside the plastic
> top-edge RF window. This run's `integration.rf` passed only because it counted the path through the LCD module
> as open. v84 treats displays and batteries as RF-opaque, and on v84 this build fails that gate.

## What this run is

The first chip-down SoC build: RK3566 + LPDDR4X + eMMC on an 8-layer, 0.8 mm board of 28 x 125 mm, built at JLCPCB.

| | Result |
|---|---|
| Main board | 156 parts, 543 nets, 72k track segments, 1,338 vias, 12 zones; 0 DRC errors, 0 unconnected |
| DDR | 4 byte lanes + CA length-matched (DQ about 18.67 mm each), about 39 ohm against a 40 ohm target, over reference planes (`board.high_speed`, v70 plane rule) |
| Display | Sharp LQ084R1SX01 on both DSI ports (dual 4-lane), impedance-checked pairs |
| USB-C daughterboard | 0 P0 in its final review; CC protected by a CC-rated TVS (`board.cc_protection`) |
| Rear | 14 mm corners; round raised camera ring, mic hole and flash at the measured positions (owner feedback on i1) |
| Battery | fills 77% of the free floor |

Review P0s on the main board fell from 10 (round 1) to 3, but the 3 are different issues each round.

**Time:** about 18.5 h of pipeline time over four runs. i2 started on v71, was killed by a machine reboot at 11:55
IST, resumed on v71, moved to v74 (pair-naming fix), and was resumed again on v74 after its v74 venv was found to
lack the render extras (see v83 in EXPERIMENTS.md). Electrical took about 9 h; the 8-layer main board's three
review rounds each found new faults.

## Inputs

![front_back](inputs/front_back.jpg) ![rear_side](inputs/rear_side.jpg) ![teardown](inputs/teardown.jpg)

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

| Inside (shells hidden, every cable) | Inside from below |
|---|---|
| ![](render-inside.jpg) | ![](render-inside-under.jpg) |

**Actuators** (each button / crown / window next to the part it works, checked against the KiCad 3D model of that part):

![](render-actuators.jpg)

## Run

- Pipeline v74, label `i2-v74-resume2`, agent `copper-pilot`, status **fail**, wall clock **172.2 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - electrical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - mechanical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - integration: 2.8 min, 0 agent turns, verdict PASS
  - package: 3.8 min, 0 agent turns, verdict ?
  - judge: 139.0 min, 2 agent turns, verdict PASS
  - final: 25.3 min, 0 agent turns, verdict FAIL
- Gates: **FAIL** {'PASS': 39, 'WARN': 4, 'FAIL': 1, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **9/10** (form 9); top differences: Enclosure depth is 9.4 mm (vs ~6.3 mm on the reference tablet) as explicitly specified to house the 3.2 mm Sharp LQ084R1SX01 display stackup and 3.8 mm battery allowance.; The top edge wall includes a flush rectangular plastic RF window insert over the Wi-Fi antenna as requested by the specification.; The side-wall magnetic stylus charging strip and rear brand logo present in the reference photos are omitted per prompt and out-of-scope rules.

## Design summary

- 8.4-inch 1600x2560 dual-DSI Android tablet with RK3566 SoC, 4 GB LPDDR4X, 64 GB eMMC 5.1, RK817 PMIC, CNC aluminium back shell, dual cameras, stereo speakers, and USB-C daughterboard
- MCU: Rockchip RK3566 quad-core Cortex-A55 SoC (LCSC C2943786, BGA-565 15.5x14.4mm)
- Power: 1S 3.8V 5600mAh (21.28Wh) Li-Po battery pack via 3-pin connector + USB-C 5V/3A sink (5.1k CC pull-downs on daughterboard) -> RK817-5 PMIC (charger, fuel gauge, 5 bucks, 9 LDOs, audio codec) + RK860-0 (TCS4525-class) external VDD_CPU buck + TPS61165DRVR WLED backlight boost + AW3641EDNR flash LED boost
- Board: 28.0 x 125.0 mm, 8 layers, jlcpcb
- Envelope: 134.0 x 198.0 x 9.4 mm
- Decision: Bring-up risk 1: RK3566 dual-DSI pixel clock vs Sharp LQ084R1SX01 1600 x 2560 resolution -> Drive Sharp LQ084R1SX01 in 8-lane dual-channel MIPI-DSI mode (DSI0 + DSI1) and reduce refresh rate to 50-54 Hz if 60 Hz exceeds VOP2 pixel clock
- Decision: Bring-up risk 2: SoC upgrade path for full 1600 x 2560 @ 60+ Hz -> Document Rockchip RK3576 as the architectural SoC upgrade path
- Decision: Sharp LQ084R1SX01 dual-DSI FPC pinout modelling -> Model the 40-pin 0.5 mm display FPC connector (J1, FPC-0.5HF-40PWBH10) after the closest Sharp dual-DSI sibling (Sharp LQ101R1SX01) with separate WLED anode/cathode pins driven by mainboard TPS61165DRVR boost converter U6
- Decision: PMIC LCSC live stock compliance (RK817-5 vs RK809-5) -> Specify Rockchip RK809-5 (LCSC C2939628, stock > 1100) on the shared QFN-68 7x7 mm RK817-5/RK809-5 footprint alongside TCS4525-compatible RK860-0 (LCSC C19188628) external VDD_CPU buck
- Decision: Power path verification and current budget (2.4 W typical, 6.0 W peak) -> USB-C 5V/3A (5.1k CC pull-downs, <=5.5V max at PMIC input protected by usbc_board U2 TPS259470ARPWR 5.26V OVP / 3.33A OCP eFuse) and 1S Li-Po (3.0-4.35V, 21.28 Wh) -> PMIC 5x bucks (VDD_LOGIC 0.9V@1.5A, VDD_GPU 0.9V@2.0A, VCC_DDR 1.1V@1.2A, VCC_3V3 3.3V@1.5A, VCC_1V8 1.8V@1.0A) + 9x LDOs + RK860-0 VDD_CPU (0.8-1.15V@4.0A) + TPS61165DRVR WLED boost (24V@60mA) + AW3641EDNR flash boost (5V@500mA pulse)
- Decision: Firmware flashing and Maskrom recovery path -> Route RK3566 USB_OTG0_DP/DM directly via the 16-pin FPC (J6 -> usbc_board J2 -> USB-C receptacle J1) with no hub or mux in the path, and provide TP_MASKROM (relocated adjacent to U3.M6 with 1 kOhm series isolation resistor R26 and 22 Ohm EMMC_CLK series damping resistor R25) + UART2 debug test pads (TP_UART2_TX, TP_UART2_RX, TP_GND)
