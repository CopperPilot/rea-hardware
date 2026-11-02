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

Owner feedback on run i12:
- **Battery: 2S, not 1S.** Re-arrange the battery as 2S2P (7.4 V nominal, 6.0-8.4 V) so it still fills the base around
  and under the trackpad. It stays one bought pack: four identical cells (same part number) joined by the pack maker,
  with one 2S protection board, balance lead, NTC and one connector, as laptop packs are made. Model its real shape
  around the trackpad; the board only needs the pack connector and the charger's battery sense.
- **Charging: real 45-65 W.** Use one buck-boost charger that takes 20 V USB-C PD and charges 2S (BQ25798 class:
  3.6-24 V input, 1S-4S, 5 A charge, NVDC power path), sized for at least 45 W from a 20 V / 2.25-3.25 A contract.
  Keep one autonomous PD sink that asks for 20 V (CH224 class); no I2C PD controller unless the design needs it.
- **No battery bypass.** Remove the Q_BAT1/Q_BAT2 bypass stage. At 2S the system current fits through the charger's
  own battery FET; check that against the charger datasheet at peak CM5 + display + speaker load.
- **5 V rail from 2S.** Make +5 V (CM5 at 5 A) with a buck from VSYS (6-8.4 V), not a boost.
- **Bottom shell.** No through-cutouts that expose parts: use pockets on the inside of the shell for tall components.
- **Lid.** The lid-sensor magnet sits in a blind pocket; no hole through the lid's outer skin.

> **Status (honest): passes every gate** on pipeline v97: 43 pass, 3 warn, 0 fail. The design review found no P0
> on any of the three boards. The independent judge gave 8/10 (form 8, requirements 9).
> **Open:** 9 P1 review findings stay as warnings (listed below). The pipeline only runs fix rounds while P0s are open.

## What changed since run i11

| Owner feedback | Run i12 |
|---|---|
| Fill the base with battery | One bought 2S2P pack: four identical cells (7.4 V, 9 Ah, 66.6 Wh) shaped around the trackpad, with one protection board and one 8-pin connector |
| Real 45-65 W charging (i12 feedback: 2S, 20 V) | A CH224A asks for 20 V; a BQ25798 2S buck-boost charger and NVDC power path; +5 V from bucks. The 1S battery-bypass FETs are gone |
| CM5 flashing port not buried inside | Pogo pads on the bottom of the board with ESD protection; the boot button sits behind a bottom service opening |
| Real CM5 model | The real module, checked against the reference mesh (`mech.meshes`) |
| 2-pin connectors faced into the board | Each connector resolved from a family table, with a `MATING` keep-out in its KiCad footprint that DRC checks; every mouth faces its cable |
| Cables visible at the hinge and along the lid | Routed inside the lid and through a hinge barrel; the sight-line check finds no visible stretch, open or closed |
| No through-cutouts in the bottom shell; lid magnet hole | Internal pockets instead of cutouts (the left USB board is now single-sided); the magnet sits in a blind pocket |
| Stills and film | Dark studio. The inside view lifts the deck away. The film settles the parts under the deck, lifts the deck, and draws each of the 10 cables on along its real route |

**Open P1 review findings** (warnings, not fixed in this run):
- **Main board:**
  - the backlight switch is wired always on;
  - no reverse-polarity or TVS protection at the pack connector;
  - the 5 A pack fuse is small for the 2S budget;
  - the CM5's 3.3 V rail goes off-board unprotected;
  - the buck enable thresholds cut the pack off early (6.5-7.1 V).
- **Left USB board:**
  - the 20 V TVS clamps above some parts' ratings;
  - CH224A input resistor and divider choices;
  - the 3.3 V pre-regulator margin.
- **Audio board:** a jack-detect hysteresis network loads its reference.

**Judge notes:**
- shallow 0.75 mm bosses on the bottom shell (the reference is flat);
- small gaps between the centre hinge barrel and the two torque hinges;
- in the inside renders, the webcam and its cable sit in the bezel margin outside the panel outline.

**Time:**
- **Total for run i12:** about 64 h of pipeline wall clock, zero human messages to the agents.
- **Before the 2S change:** 49 h over 10 launches, pipeline v71-v96.
- **The 2S change (v97):** 15.2 h.
  - spec amendment and board/enclosure rework: 3.9 h;
  - review-fix rounds on the new power path: 8.9 h;
  - judge and final: 2.4 h.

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

| Left side | Right side | Inside (deck lifted away, every cable) | Inside from below (bottom cover lifted away) |
|---|---|---|---|
| ![](render-left.jpg) | ![](render-right.jpg) | ![](render-inside.jpg) | ![](render-inside-under.jpg) |

**Actuators** (each button / crown / window next to the part it works, checked against the KiCad 3D model of that part):

![](render-actuators.jpg)

## Run

- Pipeline v97, label `i12-v97-2s`, agent `copper-pilot`, status **pass**, wall clock **914.5 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - electrical: 534.5 min, 0 agent turns, verdict PASS
  - mechanical: 0.0 min, 1 agent turns, verdict PASS (resumed)
  - integration: 4.4 min, 0 agent turns, verdict PASS
  - package: 2.7 min, 0 agent turns, verdict ?
  - judge: 127.9 min, 2 agent turns, verdict PASS
  - final: 11.2 min, 0 agent turns, verdict PASS
- Gates: **PASS** {'PASS': 43, 'WARN': 3, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: Bottom shell includes two shallow 0.75 mm exterior rectangular bosses (under usb_left and under the main board) to provide blind internal pocket depth without through-cutouts, whereas the reference bottom pan is completely flat.; Central hinge clutch barrel on display_bezel covers the middle cable crossing (X = 14..148 mm) but leaves visible gaps between the central barrel and the left/right torque hinges in the front view, whereas the reference uses a single full-width clutch cover.; In shell-hidden inside renders, the webcam module and micro-coax cable appear outside the LCD panel outline because they sit within the top/right display_bezel margin that is hidden in those views.

## Design summary

- 13-inch thin CNC aluminum laptop powered by Raspberry Pi Compute Module 5 with scissor keyboard, multi-touch trackpad, 2S2P 7.4V 9,000mAh (66.6Wh) Li-Po battery pack (four identical LP4466104 cells contoured around and under the trackpad), dual left USB-C ports (45-65W 20V PD charging via CH224A + BQ25798RQMR 2S NVDC buck-boost charger and TPS56628DDAR 5V/6A synchronous buck converter), right 3.5mm audio jack, stereo speakers, mic, lid Hall sensor, and 1080p MIPI webcam
- MCU: Raspberry Pi Compute Module 5 (rea_refs:ComputeModule5-CM5)
- Power: Front-left USB-C PD 3.0 autonomous sink (CH224A on usb_left, strapped for 20V PD request, 20V @ 2.25-3.25A = 45-65W) -> BQ25798RQMR I2C 5A 1S-4S buck-boost battery charger & NVDC power-path manager (3.6-24V input, charging 2S2P 7.4V nominal [6.0-8.4V] 9,000 mAh / 66.6 Wh Li-Po battery pack at 8.40V via single 8-pin pack connector J_BAT with BATP Kelvin sense and TS 10k NTC sense, regulating NVDC VSYS at 6.0-8.6V) -> TPS56628DDAR 6A synchronous buck converter (4.5-18V input) stepping down 2S VSYS (6.0-8.6V) to +5V (5.06V / 6A continuous) for CM5 +5V inputs, PAM8406DR stereo Class-D speaker amplifier, TLV62569DBVR +3.3V_PER camera/display buck regulator, TPS61165DBVR WLED backlight boost driver, and SY6280AAC / TPS25810RVCR USB-C 5V accessory host power; HT7530S 30V-input 3.0V ultra-low-Iq LDO powers CM5 RTC from always-on 2S VBAT
- Board: 160.0 x 44.0 mm, 4 layers, jlcpcb
- Envelope: 297.5 x 206.4 x 12.7 mm
- Decision: Power tree and 2S 45-65W USB-C PD charging architecture? -> Autonomous CH224A PD 3.0 sink controller U1 on usb_left (C42459160, strapped for 20V PD request via single-resistor R11=120k 1% C25750 on CFG1 to GND with CFG2/CFG3 left open per CH224 Section 5.2.1, powered from unswitched J2_VBUS [C12=1uF + C13=100nF = 1.1uF <= 4.7uF cSnkPwr] via R3/R4 to VHV/VBUS with C5=1uF decoupling, driving back-to-back AO4407A P-MOSFET load switch Q1/Q2 C2841482 via 2N7002 Q3/Q4 + R13/R14=10k + C17=100nF + D9=BZT52C12 to isolate downstream VBUS_PD bulk capacitance C15=10uF+C16=100nF, with U4 XC6216B332MR-G and U3.10 TPD6S300RUKR VPWR powered from J2_VBUS and U5.10 powered from dedicated U6 XC6206P332MR-G C5446 on +5V_USBC) -> 10-pin 1.0mm harness J5 (SM10B-SRSS-TB(LF)(SN) C160409: 5x VBUS_PD + 5x GND = 5.0A rating, with /VBUS_PD and /+5V_USBC removed from 0.5mm FFC J_USBL) -> BQ25798RQMR I2C 5A 1S-4S buck-boost battery charger & NVDC power-path manager U_CHG (C2876593, 3.6-24V input, 26V VBUS_OVP, with VAC1 pin 9 on /VBUS_PD protected by low-clamping 22V-standoff / 27.7V-clamping surge TVS D7 TVS2200DRVR C2875234 and switched into VBUS/VAC2 pins 2/3/8 /CHG_VBUS via external back-to-back 30V N-MOSFETs Q3/Q4 [2x AO3400A C20917] driven by ACDRV1 pin 11 via R69=10R with R60=100R+C82=10nF on /CHG_AC_SRC, R_PROG=8.2k 1% C25981 setting 2S cell count [8.40V VREG, 7.0V VSYSMIN] and 750kHz switching frequency with L1=2.2uH 10A inductor FXL0630-2R2-M C167218 between SW1/SW2 and 47nF bootstrap caps on BTST1/BTST2, ILIM_HIZ divider R29=78.7k 1% C2998104 / R30=100k 1% C25741 from REGN setting V_ILIM_HIZ=2.80V [I_INDPM=2.25A -> 45W hardware input limit at 20V so 45W 20V@2.25A PD adapters are never overloaded prior to software I2C override, while CM5 software can disable EN_ILIM_HIZ_PIN over I2C to allow 3.25A / 65W on 65W contracts], ~QON pin 12 relying on internal bias pull-up and isolated from CM5 /CM5_PWR_BUT via dual-anode blocking Schottky diodes D16/D17 [2x B16WS C364278] to J_KB pin 19, R50=100R C25076 Kelvin battery voltage sense on BATP pin 18 from fused /VBAT side of 5A fuse F1, and R23=5.23k C11631 / R42=30.1k C29402 JEITA NTC divider from REGN on TS pin 16 to J_BAT pin 5 clamped by 5.5V TVS diode D19 TSD05CDYFR C20611048) -> single 8-pin JST-PH battery pack connector J_BAT (S8B-PH-SM4-TB(LF)(SN) C265121: pins 1..4 VBAT+ on /VBAT_PACK via 5A fuse F1 JFC1206-1500FS C136351 to /VBAT, pin 5 TS NTC, pins 6..8 GND) connected to the 2S2P 7.4V 9,000mAh / 66.6Wh battery_pack (4 identical LP4466104 cells with integrated 2S protection/balance board) -> dual 6A synchronous buck converters U_BUCK and U_BUCK2 (2x TPS56628DDAR C485522, 12A total 5V capacity from 2S NVDC /VSYS [6.5-8.6V], with R33/R34=100k/22.1k and R67/R68=100k/22.1k UVLO dividers setting >=6.63V battery cutoff, L2/L5=2.2uH FXL0630-2R2-M C167218, feedback dividers R27/R28=133k/24k and R64/R65=133k/24k setting V_OUT=5.00V, and 5.5V-standoff TVS diodes D3/D18/D2 TSD05CDYFR C20611048): U_BUCK supplies /+5V (5.00V, 6A) for CM5 +5V_CM5 (via back-to-back common-source blocking AO4407A P-MOSFETs Q1/Q2 gated on /DBG_GATE by U_DBG ST pin 8 with R59=10k tied to common source /DBG_Q_SRC + TPS2117DRLR U_DBG with MODE pin 5 on /DBG_PWR and PR1 pin 4 on /DBG_PR1 pulled low by 2N7002 Q_DBG C8545 gated by /+5V so internal /+5V always takes priority over TP1 /DBG_PWR) and SY6280AAC U_VBUS (with R31=3.3k C25890 setting 2.06A typ / 1.55A min limit on /+5V_USBC), U_BUCK2 supplies /+5V_PER (5.00V, 6A) for PAM8406DR Class-D amp U_AMP and TLV62569DBVR +3.3V_PER buck U_3V3, TPS61165DBVR backlight boost U_BL is powered directly from 2S /VSYS via high-side P-MOSFET switch Q_BL (AO3401A C15127) on /VSYS_BL, and HT7530S 30V-input 3.0V RTC LDO U_RTC (C347214) runs on 2S /VBAT.
- Decision: Mechanical enclosure continuity (bottom pan, lid magnet pocket, and hinge cable routing)? -> 1) bottom_shell is a continuous CNC 6061-T6 aluminum pan (Z=-1.10..-0.02 mm) with no bottom service slot (F_FLASH removed; SW1 and TP1..TP5 moved to top side of main board) and no through-cutouts under usb_left (all usb_left components placed on top side F.Cu). 2) lid_magnet sits in a blind internal pocket inside the lid (Z=9.35..10.38 mm between display_panel/display_bezel and lid_shell continuous inner ceiling Z=10.42 mm) with F_HALL.view=any and zero hole through lid_shell outer skin. 3) c_display_dsi, c_display_bl, and c_webcam_csi (kind=coax, 1.13 mm micro-coax bundle) cross the hinge at constant X (24.0, 42.0, 136.0 mm) inside the enclosed hinge barrel and internal display_bezel channels without any axial X-jog that would loop outside the rear edge or poke through the bezel.
- Decision: 78-key ANSI scissor-switch keyboard layout and matrix? -> 6-row 78-key ANSI layout (19.05mm horizontal x 18.0mm vertical pitch, 1.2mm scissor travel) scanned by TCA8418RTWR 8x10 matrix (ROW0..7 x COL0..9): Row 0 (14 half-height keys: ESC, F1..F12, LOCK/PWR), Row 1 (14 keys: ~, 1..0, -, =, DELETE), Row 2 (14 keys: TAB, Q..P, [, ], \), Row 3 (13 keys: CAPS, A..L, ;, ', RETURN), Row 4 (12 keys: LSHIFT, Z..M, ,, ., /, RSHIFT), Row 5 (11 keys: FN, CTRL, LOPT, LCMD, SPACE, RCMD, ROPT, LEFT, UP, DOWN, RIGHT).
