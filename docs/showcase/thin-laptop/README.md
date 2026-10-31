# Thin laptop (CM5)

> Build a thin laptop like the one in these photos: aluminum chassis, clean keyboard, thin display, big
trackpad, similar dimensions. Use a Raspberry Pi Compute Module 5 as the brain; our main PCB is a small
carrier board that handles the module, keyboard, trackpad, USB-C charging and data, speakers, mic,
headphone jack, a lid sensor and a webcam above the display. Ports: 2 USB-C on the left, 1 headphone jack on
the right. Focus on battery life (standard LiPo packs fill the rest of the body). Daughter boards connect to
the main board with ribbon cables. Every part must be real and assemblable by JLCPCB.

It must open and close like a laptop: the lid carries the display and webcam on real torque hinges, and the
build video must show it opening and closing. Show every ribbon cable and how it connects: display to the main
board through the hinge, keyboard and trackpad to the main board, daughter boards to the main board, and the
battery. The USB-C ports and headphone jack must be visible on the edges.

Decisions already made:
- Keyboard: a bought laptop keyboard module (scissor switches, printed legends, FPC tail into the carrier
  board). Specify it in detail from a dimensioned drawing (outline, key layout, mounting tabs, tail position,
  pin count and pitch) so the assembly and collision checks are real. Every key's legend must be readable.
- Hinge: a pair of bought laptop torque hinges.
- Battery: standard LiPo packs with their wire lead into a board connector (no ribbon needed there).
- USB-C: the front-left port is the charging port (USB-C PD sink, about 45-65 W, using one integrated PD charger
  chip with its reference design) and also carries data; the second left port is data plus 5 V out for
  accessories. Both look identical on the edge.

Owner feedback on run i11:
- **Battery.** Fill the base with battery the way the reference's teardown does. Use several flat Li-Po cells in
  parallel around and under the trackpad; empty floor is wasted runtime.
- **CM5 flashing port.** Put it on test or pogo pads, or behind a service opening. Never a USB-C buried inside the
  case.
- **CM5 model.** Use the real module model from `rea-hw ref cm5`.
- **Cables.** The display and camera cables run inside the lid, behind the bezel, never along its outside edge.

> **Status (honest): not passing.** Run i12 fails one gate, `review.design`, with 4 P0s across two boards. Those reviews
> date from Oct 30, and the boards changed after them; the last pass ran with `--no-review`, so the review was not repeated.
> Two of the four look addressed in the current schematic but are not re-verified: the CH224A PD sink is now on
> `usb_left`, and the amplifier inputs now have an AC-coupled input network. Two are still in the design: the
> Q_BAT1/Q_BAT2 battery bypass between VBAT and VSYS (main board) and the TLV1701 reverse-current comparator (usb_left).
> All 45 other gates pass or warn. The independent judge gave 7/10 (form 8); its notes are under **Run** below.
> The charger tops out at about 36-39 W, below the 45-65 W asked for, because the 1S charger cuts off above 13.5 V.

## What this run fixed from run i11

| i11 problem or owner feedback | i12 |
|---|---|
| Battery left most of the base empty | Four flat Li-Po cells in parallel (1S4P, about 21 Ah) around and under the trackpad, each on its own fused connector |
| CM5 flashing USB-C buried inside the case | Pogo pads on the bottom of the board with ESD protection, and the boot button behind a bottom service opening |
| CM5 drawn as a stand-in block | The real module model, checked against the reference mesh by `mech.meshes` |
| 2-pin cable connectors faced into the board | Every connector is resolved from a family table, its plug zone is a `MATING` keep-out in the KiCad footprint (KiCad DRC catches anything in it), and the mouth must face its cable. Seven main-board connectors were turned in place with `rea-hw turn-connector`; DRC is clean |
| Display and camera cables visible at the hinge and along the lid edge | Cables run inside the lid and through a hinge barrel (radius 2.35 mm); `integration.cables` sight-line check finds no visible stretch in the open or closed pose |
| Build video jumped around and parts passed through the keyboard | New cinematic film: hero push-in, explode in assembly order, board interlude, reassemble, end card (dark studio, no tinting) |

**Time:** about 49 h of pipeline wall clock over 10 launches from Oct 29 to Oct 31 (pipeline v71 to v96), zero human
messages to the agent. Several hours of that were lost to a hosted-service outage (failed turns, now retried with back-off since v94),
and about 1.5 h to the agent re-routing connectors by hand (now a single `turn-connector` call since v93).

![ports](render-ports.jpg)

## Inputs

![board_in_hand](inputs/board_in_hand.jpg) ![keyboard_top](inputs/keyboard_top.jpg) ![logic_board](inputs/logic_board.jpg) ![open_side](inputs/open_side.jpg) ![teardown_exploded](inputs/teardown_exploded.jpg) ![teardown_shells](inputs/teardown_shells.jpg)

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

- Pipeline v96, label `i12-v96-integration`, agent `copper-pilot`, status **fail**, wall clock **222.9 min**, zero human messages.
  - scope: 0.5 min, 0 agent turns, verdict PASS
  - electrical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - mechanical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - integration: 108.6 min, 2 agent turns, verdict PASS
  - package: 4.2 min, 0 agent turns, verdict ?
  - judge: 85.9 min, 3 agent turns, verdict PASS
  - final: 21.6 min, 0 agent turns, verdict FAIL
- Gates: **FAIL** {'PASS': 42, 'WARN': 3, 'FAIL': 1, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **7/10** (form 8); top differences: Webcam CSI ribbon cable (c_webcam_csi) routes along the outer right and top perimeter edges of the display panel in the internal renders, and the webcam module protrudes above the top edge of the display panel.; Front-left USB-C PD charging circuit is limited to 12V / 36-39W (below the requested 45-65W) due to the 1S BQ25895RTWR charger's 13.5V ACOV ceiling, and uses dual CH224A + FUSB302BMPX PD controllers with discrete protection rather than one integrated 45-65W PD charger chip.; Bottom shell has four unintended small rectangular component-clearance cutouts on the upper right exposing internal SMD parts, and the exterior lid shell has a small square through-hole punched left of center for the Hall sensor magnet.

## Design summary

- 13-inch thin CNC aluminum laptop powered by Raspberry Pi Compute Module 5 with scissor keyboard, multi-touch trackpad, 4-cell parallel Li-Po battery array, dual left USB-C ports, right 3.5mm audio jack, stereo speakers, mic, lid Hall sensor, and 1080p MIPI webcam
- MCU: Raspberry Pi Compute Module 5 (rea_refs:ComputeModule5-CM5)
- Power: Front-left USB-C PD 3.0 sink (CH224A, 12V 3.75A 45W request via 24k CFG1 resistor) -> BQ25895RTWR 5A 1S Li-Po buck charger & NVDC power path (3.9-14V input, charging 1S4P 21,000 mAh Li-Po array at 4.20V) -> TPS61088RHLR 10A synchronous boost converter generating +5V (5.05V/5A) for CM5 +5V inputs and SY6280AAC 5V accessory VBUS switch; CM5 internal PMIC supplies +3.3V and +1.8V; TPS61165DBVR boost LED driver powers display backlight from +5V with GPIO12 PWM dimming
- Board: 160.0 x 44.0 mm, 4 layers, jlcpcb
- Envelope: 297.5 x 206.4 x 12.7 mm
- Decision: Power tree and datasheet limit verification? -> Autonomous CH224A hardware PD 3.0 sink controller U11 (R28=24k CFG1 for 12V cold-boot negotiation) + FUSB302BMPX DRP/DRD PD 3.0 controller U1 (with I2C/INT pull-ups R8/R9/R10 biased from always-on 3.3V LDO U4 + 10k series isolation resistors R29/R30/R31 to CM5) negotiating <=12V PDOs (5V/9V/12V @ 3.0A = 36W Fixed PDOs and 12.0V-12.6V @ 3.25A = 39-41W PPS APDO, strictly <=12.6V below BQ25895RTWR 13.5V min ACOV threshold -> 36-39W max input power) -> BQ25895RTWR 1S Li-Po battery charger & NVDC VSYS (3.9-14.0V operating input, 13.5V min / 14.0V typ ACOV, dual-stage hardware ILIM on pin 10 [/CHG_ILIM]: R22=330R C25104 sets I_INMAX=0.985A min / 1.08A typ at un-negotiated 5V, while D15 BZT52C5V1 5.1V Zener C173407 + R64=4.7k/R68=10k on /PD_HV_EN turns ON Q4 2N7002 at VBUS_PD >= 9V to parallel R63=130R 1% C477610 for R_ILIM = 330R || (130R + R_DS(on)) = 94.0 ohm <= 105 ohm -> I_INMAX(min) = 3.36A > 3.10A [3.78A typ], parallel 24A/6.5mOhm dual-AO4407A battery discharge bypass stage Q_BAT1+Q_BAT2 [2x C2841482] across /VBAT to /VSYS disabled during all >=4.0V VBUS charging modes by Q2 2N7002 on 5V-active /VBUS_DET [R67=4.7k/R65=10k] and enabled on battery discharge by Q3 2N7002 so 11.4-13.2A peak battery discharge bypasses U_CHG internal 9A BATFET OCP, /CHG_QON pulled up to /VBAT by R25=100k and diode-coupled via D16/D17 B16WS C364278 + R66=100k to /PWR_BUT for Ship-Mode wake and 8-16s hardware reset, and off-board 10k battery-bay NTC probe header J_NTC [S2B-PH-SM4-TB(LF)(SN) C295747] + C59=100nF filter with R23=5.23k/R42=30.1k JEITA TS divider across J_BAT1..J_BAT4 [S2B-PH-SM4-TB(LF)(SN) C295747], 2.5A fuses F1..F4 [JFC0603-1250FS C136332], and 0.02R 1W 1206 ballast resistors R38..R41) -> TPS61088RHLR (5.04V synchronous boost with R30=68k C36871 setting 11.9A min / 14.3A typ switch current limit, FXL0630-1R0-M 1.0uH inductor L2, 4x 22uF 25V X5R 0805 output capacitors C14, C15, C64, C65 [CL21A226MAQNNNE, C45783, 88uF nominal] + C16=100nF on /+5V at VOUT/PGND, and 4x 22uF 25V X5R 0805 input capacitors C5, C6, C66, C67 [CL21A226MAQNNNE, C45783, 88uF nominal] + C10=100nF on /VSYS at SYS and L2) -> CM5 +5V pins (77..87 on /+5V_CM5 via Q1 AO4407A 12A 13mOhm SOP-8 P-MOSFET C2841482 directly from /+5V in parallel with U_DBG TPS2117DRLR C22399676 [R58=100k/R7=10k auto-switchover mode] for TP1 DBG_PWR, buffered by C55=22uF + C56=22uF + C54=100nF), PAM8406DR stereo Class-D speaker amp U_AMP (powered from /+5V with Pin 9 MODE pulled High to /+5V via R71=10k C25744 for Class-D operation, and EMI-filtered on /SPKL_P/N and /SPKR_P/N by 4x BLM18PG121SN1D 120R@100MHz 2A ferrite beads FB1..FB4 C14709 + 4x 1nF 50V X7R 0402 capacitors C60..C63 C1523), U_VBUS (SY6280AAC, R31=10k C25744 -> 0.68A limit for 0.5A +5V_USBC port), U_5V_SW + TPS61165DBVR U_BL backlight, TLV62569DBVR U_3V3 (/+3V3_PER with R9=2.2k/R10=2.2k I2C0 pull-ups), and XC6206P302MR-G 3.0V RTC LDO U_RTC powered directly from always-on /VBAT.
- Decision: CM5 USB flashing vs user USB host ports? -> CM5 USB2_P/N (pins 105/103) wired directly with no hub/mux to bottom pogo pads TP2/TP3 with ultra-low-capacitance (0.35pF) USB 2.0 ESD array U_ESD (USBLC6-2SC6, C2687116), TP1 (DBG_PWR) protected by unidirectional 5.0V 890W SOD-323 TVS D4 (PESD5V0S1UA,115, C179414) and routed to VIN1 of U_DBG (TPS2117DRLR, C22399676, 4.0A 2:1 power multiplexer in auto-switchover ideal-diode mode with R58=100k C25741 / R7=10k C25744 on /DBG_PR1 keeping V_PR1=0.455V < 1.0V so internal 5.04V /+5V takes priority whenever U_BOOST is active and TP1 powers /+5V_CM5 only when /+5V is off, and R59=10k pull-up on /DBG_ST) while normal 5A CM5 power flows directly from /+5V through Q1 (AO4407A, C2841482, 12A 13mOhm SOP-8 P-MOSFET gated off with reverse-biased body diode when /+5V is 0V and TP1 DBG_PWR is active) into /+5V_CM5 (dropping <65mV at 5.0A and decoupled adjacent to U1 pins 77-87 by C55=22uF + C56=22uF 16V 0805 C98190 + C54=100nF), TP4 (GND), TP5 (PMIC_EN reset pogo pad with PESD5V0S1BA TVS D6), USB_OTG_ID (pin 101) tied for device boot, and nRPIBOOT (pin 93) pulled low by SW1 tactile switch (with PESD5V0S1BA TVS D5) behind bottom service opening F_FLASH.
- Decision: 78-key ANSI scissor-switch keyboard layout and matrix? -> 6-row 78-key ANSI layout (19.05mm horizontal x 18.0mm vertical pitch, 1.2mm scissor travel) scanned by TCA8418RTWR 8x10 matrix (ROW0..7 x COL0..9): Row 0 (14 half-height keys: ESC, F1..F12, LOCK/PWR), Row 1 (14 keys: ~, 1..0, -, =, DELETE), Row 2 (14 keys: TAB, Q..P, [, ], \), Row 3 (13 keys: CAPS, A..L, ;, ', RETURN), Row 4 (12 keys: LSHIFT, Z..M, ,, ., /, RSHIFT), Row 5 (11 keys: FN, CTRL, LOPT, LCMD, SPACE, RCMD, ROPT, LEFT, UP, DOWN, RIGHT).
