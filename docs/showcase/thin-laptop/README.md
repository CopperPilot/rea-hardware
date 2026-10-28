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

> **Status (honest): not passing.** It fails one gate, `review.design`, on one P0: a dead-battery / ship-mode
> USB-C start-up brownout loop. The 5 V buck U3's EN is tied to VSYS (7.92 V) while the charger's D+/D- float, so
> the input stays at the 500 mA (2.5 W) pre-contract limit. Every other v62 gate passes, and the independent judge
> gave 8/10 (form 8, features 8, requirements 9). The same class of fault was fixed in an earlier round and came
> back: each datasheet review round surfaced about 2 new power-path P0s.

## What this run fixed from run i7 (the previous laptop showcase)

| i7 problem | i11 |
|---|---|
| Both USB-C receptacles faced into their daughter board | Both USB-C ports and the headphone jack face out through their openings (`integration.mating`, `board.port_facing`, and the look-through render below) |
| CM5 socket models squashed to 12% | Real models at their library placement (`kicad.models`, including LCSC/EasyEDA parts since v56) |
| Speaker and keyboard connector models rotated 180° to pass the cable-edge rule (found mid-run by v56) | Footprints rotated for real and models restored; integration still passes |

**Time:** about 20 h over three pipeline versions (v47, then resumes on v57 and v62).
- Electrical: about 10 h. The CM5 main board went through three review rounds of capped fix turns.
- Judge revisions: about 5 h, closing power-path P0s one or two at a time.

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

- Pipeline v62, label `i11-v62-resume`, agent `copper-pilot`, status **fail**, wall clock **240.0 min**, zero human messages.
  - scope: 0.1 min, 0 agent turns, verdict PASS
  - electrical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - mechanical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - integration: 3.3 min, 0 agent turns, verdict PASS
  - package: 8.7 min, 0 agent turns, verdict ?
  - judge: 201.6 min, 3 agent turns, verdict PASS
  - final: 24.9 min, 0 agent turns, verdict FAIL
- Gates: **FAIL** {'PASS': 32, 'WARN': 4, 'FAIL': 1, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: The rear RF hinge cover (rf_hinge_cover) is much narrower than the inter-hinge span, leaving the main carrier PCB visible through the rear hinge slot in render-rear.png.; The right-edge headphone jack opening is a wide rectangular slot that exposes the audio_board PCB edge and rectangular jack body instead of a flush circular 3.5mm hole.; A small rectangular cutout for the lid magnet/sensor is visible as a white through-hole on the upper-left display bezel in the front and isometric renders.

## Design summary

- 13-inch aluminum clamshell laptop powered by Raspberry Pi Compute Module 5 with 60W USB-C PD charging, 78-key scissor keyboard, large glass trackpad, stereo speakers, mic, webcam, and 36.5Wh LiPo battery
- MCU: Raspberry Pi Compute Module 5 (CM5) mounted on dual Hirose DF40C-100DS-0.4V(51) (LCSC C597931) B2B connectors
- Power: Front-left USB-C DRP/DRD PD 3.0 controller FUSB302BMPX (LCSC C132291, powered from +3V3 on VDD/VCONN with hardware dead-battery Rd on CC1/CC2, supporting 20V/3A 60W PD Sink with DR_Swap to DFP Host and Rp advertisement + BQ25792 5V OTG Source mode for USB peripherals) switching AON7403 (LCSC C5310961, 30V 13mOhm DFN3x3 P-FET Q1 with R2=100k/R3=15k gate bias clamped by BZT52C10 D4) into integrated 3S buck-boost charger BQ25792RQMR (LCSC C2862876, 3.6-24V input, 2.2uH 14A/8A inductor L1 IHLP2525CZER2R2M01 C540967, hardware ILIM_HIZ set via R33=8.2k/R34=10k to 2.18A <=2.25A for 45W PD adapters, 3S 11.1V/12.6V LiPo battery pack, NVDC VSYS 9.0-12.6V, with ~QON pin 12 woken from Ship Mode by power key J_KBD.20 via LBAT54CLT1G dual Schottky D11), feeding 5V/8A synchronous buck regulator TPS568215RNNR (LCSC C473367, 2.2uH 18A/12.9A inductor L2 XAL7030-222MEC C19191686) for +5V_SYS (with U6 TPS61165 supplied directly from VSYS and J2 VBUS switched via 20V-tolerant reverse-blocking TPS25942ARVCR eFuse U7 controlled by TUSB320LIRWBR DFP controller U11); CM5 internal PMIC supplies +3V3 logic rail
- Board: 160.0 x 42.0 mm, 4 layers, jlcpcb
- Envelope: 297.5 x 206.4 x 12.7 mm
- Decision: Power tree and voltage compliance across all hops? -> Front-left USB-C DRP/DRD PD 3.0 controller FUSB302BMPX (LCSC C132291, powered from +3V3 on VDD and +5V_VCONN via 453mA current-limited SY6280AAC switch U13 with R57=15k on VCONN, with hardware dead-battery Rd on CC1/CC2, 2x 330pF 50V C0G cReceiver capacitors C68/C69 C13533 on PD_CC1/PD_CC2, 28V-rated VBUS sense pin, I2C1 on SDA1/SCL1, and PD_INT_N on CM5 GPIO6 pulled up via R1=10k; protected by SMAJ20A 20V surge TVS D5 plus R52=2R + C59=4.7uF 50V damped RC bulk snubber on VBUS_IN and PESD5V0S2BT 5V low-clamping TVS array D7 on PD_CC1/CC2) -> back-to-back AON7400A 30V 40A 7.7mOhm PDFN3.3x3.3 N-FETs Q3 (ACFET1) and Q1 (RBFET1) (driven by U2.11 ACDRV1 via R2=1k, C60=1nF, and BZT52C12 D4) -> BQ25792RQMR integrated 3S buck-boost charger and 5V OTG source (3.6-24V operating input, 30V abs max, L1 IHLP2525CZER2R2M01 2.2uH Isat=14.0A/Irms=8.0A inductor, D+/D- left open for USB-C compliant 500mA default pre-contract IINDPM startup, hardware ILIM_HIZ set via R33=47k/R34=100k to I_ILIM_HIZ=3.00A for 20V/3A 60W PD, external N-MOSFET Q4 AON7400A driven by SDRV pin 24 between J_BAT.1/2 and U2.BAT to block battery discharge in Ship Mode, and pin 12 ~QON woken from Ship Mode by power key J_KBD.20 via LBAT54CLT1G dual Schottky D11 and AO3400 N-MOSFET timer Q5 C5224189 + C61=22uF + R54=909k + R58=200k pulling CHG_QON_N directly to 0.23V < 0.4V for 3.42s without triggering 8-12s ~QON reset on long button holds; charges 3S LiPo at 9.0-12.6V, regulates NVDC VSYS at 9.0-12.6V, and supplies 5V OTG on VBUS_OUT->VBUS_IN when FUSB302B detects a USB peripheral on J1) -> TPS568215RNNR synchronous buck converter U3 (4.5-17V input -> +5V_SYS at 8A continuous, L2 XAL7030-222MEC 2.2uH Isat=18.0A/Irms=12.9A inductor, 4x 22uF 0805 output bulk bank C28/C29/C30/C52, EN pin 15 gated from VBAT via R35=75k/R36=10k so U3 only enables when VBAT >= 10.20V rising / 9.35V falling after dead-battery pre-charge, with PGOOD gating J_CM5A.99 PMIC_ENABLE) -> CM5 +5V pins and TPS25942ARVCR 20V-tolerant reverse-blocking 5V eFuse U7 for J2 (controlled by TUSB320LIRWBR Type-C DFP controller U11 via Q2 AO3401A and clamped by SMAJ5.0A TVS D10 and PESD5V0S2BT 5V CC TVS D8, with U6 TPS61165 backlight boost powered directly from VSYS) + dedicated TPS562201DDCR 3.3V/2A synchronous buck converter U12 (powered from VSYS with L4=4.7uH MWSA0402S-4R7MT C408337, enabled by CM5 +3V3) generating +3V3_PERIPH for display, audio codec, webcam, and trackpad while CM5 internal PMIC supplies +3V3 (<15mA load)
- Decision: CM5 flashing and boot path? -> Dedicated internal service USB-C receptacle J3 wired directly to CM5 USB2_P/USB2_N (pins 105/103) with no hub or mux, nRPIBOOT button SW1 pulling pin 93 low, and USB_OTG_ID (pin 101) pulled high for rpiboot device mode; user USB ports J1, J2 and webcam use RP1 host pairs USB3-0-D_P/N (134/136) and USB3-1-D_P/N (163/165)
- Decision: Display and backlight architecture? -> 4-lane MIPI DSI1 from CM5 combined with TPS61165DBVR constant-current WLED boost driver (powered from VSYS 9.0-12.6V with CM5 GPIO12 PWM dimming) on a 30-pin 0.5mm FPC cable through the hinge
- Decision: Detailed 78-key scissor-switch keyboard layout, key pitch, and legends? -> 6-row 78-key ANSI scissor-switch layout in 273.0 x 105.0 x 1.2 mm module (19.0 mm horizontal 1u pitch, 18.0 mm vertical row pitch for rows 2-6, 9.5 mm half-height row 1, 0.8 mm key travel): Row 1 (14x 1u half-height keys, y=5.5mm): [esc(1.5u), F1, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, lock]; Row 2 (14 keys, y=19.5mm): [`~(1u), 1!(1u), 2@(1u), 3#(1u), 4$(1u), 5%(1u), 6^(1u), 7&(1u), 8*(1u), 9((1u), 0)(1u), -_(1u), =+(1u), delete(1.5u)]; Row 3 (14 keys, y=37.5mm): [tab(1.5u), Q, W, E, R, T, Y, U, I, O, P, [{, ]}, \|(1u)]; Row 4 (13 keys, y=55.5mm): [caps lock(1.75u), A, S, D, F, G, H, J, K, L, ;:, '", return(1.75u)]; Row 5 (12 keys, y=73.5mm): [shift(2.25u), Z, X, C, V, B, N, M, <,, >., ?/, shift(2.25u)]; Row 6 (11 keys, y=91.5mm): [fn(1u), control(1u), option(1u), command(1.25u), space(5u), command(1.25u), option(1u), left(1u), up(1u half-H), down(1u half-H), right(1u)]
