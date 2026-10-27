# Thin laptop (run i7, pipeline v28-v37)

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


> **Status (honest):** every electrical, mechanical and integration gate passes, including hinge swing, cables in
> every pose, actuators, ports and RF. The judge scored 8/10 with every requirement met. The **main CM5 board's
> datasheet review could not complete**: copper-pilot's architecture reviewer timed out at 1800 s, then hit its
> 64 MB client stream cap at 2601 s (reported upstream). Its last completed review had **3 open P0s**, so this is
> not a full pass. The audio and USB-C boards have no open P0s.


> **Correction (v40, 2026-10-27):** the owner spotted both USB-C receptacles on the left daughter board **facing into the board**. Measuring it also showed the CM5 sockets and some parts with **3D models squashed to 12% height**, so the collision and fit results above were measured on parts that are not their real size. Both fail v40 (`integration.mating`, `kicad.models`).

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

- Pipeline v37, label `i7-v37`, agent `copper-pilot`, status **running**, wall clock **65.8 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - electrical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - mechanical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - integration: 0.3 min, 0 agent turns, verdict PASS
  - package: 2.5 min, 0 agent turns, verdict ?
  - judge: 62.6 min, 1 agent turns, verdict PASS
- Gates: **FAIL** {'PASS': 26, 'WARN': 2, 'FAIL': 0, 'ERROR': 1, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: Rear hinge cutout between the left and right torque hinges leaves a narrow gap exposing the internal carrier PCB edge in the rear view instead of a continuous closed hinge clutch cover.; Top-bezel webcam window is rendered as a wider rectangular module cutout at the top bezel edge rather than a small circular camera lens opening behind continuous bezel glass.; A tiny dark square artifact appears on the lower-center exterior back surface of the lid shell in the rear and exploded renders.

## Design summary

- CM5-based thin aluminum laptop with 13.0-inch MIPI DSI display, 78-key scissor keyboard, large trackpad, dual left USB-C ports (65W PD charging + 5V accessory out), right 3.5mm headphone jack, stereo speakers, mic, webcam, and lid Hall sensor
- MCU: Raspberry Pi Compute Module 5 mounted via dual 100-pin Hirose DF40C-100DS-0.4V(51) receptacles (LCSC C597931)
- Power: USB-C PD 3.0 20V/3.25A (65W) sink via HUSB238_002DD (C7471904) and SOIC-8 P-MOSFET Q1 (AO4407A C2841482, R_DS(on) = 9.5mOhm @ -10V <= 15mOhm, biased by R3=100k C25741 / R4=22k C25768 + 10V Zener D5 BZX384-B10,115 for V_SG=4.1V at 5V, 7.4V at 9V, and 10V at 20V) feeding IP2365 5V-26V 3S LiPo synchronous buck charger (C2763591) into 3S1P 11.1V (9.0V-12.6V, 55.5Wh) LiPo battery pack; battery ideal-diode controller U11 (LTC4412ES6#TRPBF C514442) + SOIC-8 P-MOSFET Q3 (AO4407A C2841482, R_DS(on) = 9.5mOhm @ -10V) and adapter Schottky D1 (SS54 C22452) feed VSYS (/SYS_MAIN_RAIL, 9.0V-20V) into Silergy SY8368AQQC 4.0V-28V input 5.0V/8A continuous (16A peak) synchronous step-down regulator (U3, C207642, integrated 20mOhm/10mOhm MOSFETs, no external catch diode D3) with 3.3uH 8.5A I_rms / 9.5A I_sat power inductor L2 (MWSA0603S-3R3MT C408446) powering CM5 +5V and supplying continuous unswitched /RAIL_5P0 via J13 to usb_c_board J5 (/+5V_SYS) for its local TUSB321RWBR CC controller (U3) and single local SY6280AAC VBUS switch (U4, gated by U3.9 ID attach output via Q1 2N7002 inverter); always-on 3.3V 3uA 40V LDO U12 (ME6203A33M3G C87842) backed by /BATT_POS continuously powers CM5 VBAT (J1.76 /CM5_RTC_BAK), and open-drain voltage supervisor U13 (TPS3808G18DBVR C129330, monitoring /SYS_MAIN_RAIL via R48=100k / R49=22k for 9.30V falling / 9.40V rising UVLO) drives CM5 PMIC_ENABLE (J1.99); CM5 internal PMIC supplies +3V3
- Board: 150.0 x 46.0 mm, 4 layers, jlcpcb
- Envelope: 297.5 x 206.4 x 12.7 mm
- Decision: Main carrier board Q1 PD gate divider (R3=100k / R4=22k), WLED boost current sense resistor (R20=1.0R for 200mA), always-on 3.3V RTC LDO (U12 ME6203A33M3G on J1.76 VBAT), and /SYS_MAIN_RAIL UVLO supervisor (U13 TPS3808G18DBVR on J1.99 PMIC_ENABLE)? -> Update PD switch Q1 (AO4407A C2841482) gate bias divider to R3=100k (0402WGF1003TCE C25741, /PD_ENTRY to /Q1_GATE) and R4=22k (0402WGF2202TCE C25768, /Q1_GATE to /PD_GATE) with 10V Zener clamp D5 (BZX384-B10,115 C118044) so V_SG = 4.10V at 5V, 7.38V at 9V, 9.84V at 12V, and 10.0V (clamped) at 15V-20V PD; reduce WLED boost driver U4 (TPS61165DBVR C58756) feedback current-sense resistor R20 (between /LED_K U4.6 FB / J3.29 and /GND_RET) from 10R to 1.0R 1% (0402WGF100KTCE C25086) to program I_LED = 0.200V / 1.0 Ohm = 200 mA full-scale; power CM5 VBAT (J1.76 /CM5_RTC_BAK) from always-on 3.3V 3uA 40V SOT-23 LDO U12 (ME6203A33M3G C87842, backed by /BATT_POS on Pin 3 VIN with 10uF 50V 0805 MLCCs C37-C38 GRM21BR61H106KE43L C440198); and add low-I_Q (2.4uA) SOT-23-6 open-drain voltage supervisor U13 (TPS3808G18DBVR C129330, powered from /RAIL_5P0 on Pin 6 VDD and Pin 3 MR with C39=100nF bypass, 300ms delay via R43=100k on Pin 4 CT to /RAIL_5P0, and monitoring /SYS_MAIN_RAIL on Pin 5 SENSE via R48=100k C25741 / R49=22k C25768 + C40=100nF for 9.30V falling / 9.40V rising UVLO) driving J1.99 (/PMIC_ENABLE, pulled up to /RAIL_5P0 via R38=10k)
- Decision: Main carrier board 5.0V/8A synchronous buck converter (U3 SY8368AQQC + L2 MWSA0603S-3R3MT), CM5 USB 2.0 OTG rpiboot mux + boot switch (U10 FSUSB42MUX + SW1 1.27-1P TPPT), and unswitched /RAIL_5P0 feed to J13 for daughter-board cold-socket gating? -> Replace non-synchronous TPS54531DDAR (U3) and catch diode D3 (SS54) with Silergy SY8368AQQC (U3, LCSC C207642, 4.0V-28V input, 8.0A continuous / 16A peak 800kHz synchronous step-down converter with integrated 20mOhm/10mOhm MOSFETs in QFN3x3-12, R17=110k C25745 / R18=15k C25756 for 5.000V output, R19=10k + C18=100pF C1546 feedforward, C17=1uF C15849 VCC bypass, R22=10k ILMT pull-down for 8A valley limit, R23=10k PG pull-up) and upgrade L2 to Sunlord MWSA0603S-3R3MT (LCSC C408446, 3.3uH, 8.5A I_rms, 9.5A I_sat >= 8.0A, 22mOhm DCR); add 2-pin SMD SPST latching slide/DIP boot switch SW1 (1.27-1P TPPT, LCSC C6386918) from /nRPIBOOT (J1.93) to /GND_RET and replace carrier switch U10 with onsemi FSUSB42MUX 2:1 high-speed USB 2.0 (720MHz) DPDT mux (U10, LCSC C11355, MSOP-10, VCC=3.3V, /OE=GND, SEL=/nRPIBOOT) routing front-left USB-C data (/USB_OTG_DP/DM on J6.8/9) to CM5 native BCM2712 USB 2.0 OTG (J1.105/103 on HSD1+/HSD1-) when /nRPIBOOT is LOW and to SL2.1A hub downstream port 3 (U9.4/3 on HSD2+/HSD2-) when /nRPIBOOT is HIGH; wire J13 (Pins 1-2) directly to unswitched /RAIL_5P0 so usb_c_board J5 (/+5V_SYS) powers its local CC controller U3 (TUSB321RWBR) continuously and gates only daughter-board VBUS switch U4 (SY6280AAC) from U3.9 (ID) via Q1 (2N7002) inverter
- Decision: Main carrier board ES8388 headphone AC-coupling capacitors (C35-C36, R46-R47), LTC4412 + AO4407A battery ideal-diode PowerPath switch (U11, Q3 replacing D2), and low-R_DS(on) SO-8 PD switch Q1? -> Insert 220uF 6.3V X5R 1206 MLCC series AC-coupling capacitors C35 and C36 (GRM31CR60J227ME11L, LCSC C412252) between ES8388 (U6) LOUT1/ROUT1 (/CODEC_LOUT1, /CODEC_ROUT1) and J8 (/HP_L, /HP_R) with 47 kOhm 0402 bleed resistors R46 and R47 (0402WGF4702TCE, LCSC C25792) to /GND_RET; replace battery OR-ing Schottky diode D2 (SS54) with ideal-diode controller U11 (LTC4412ES6#TRPBF, LCSC C514442, TSOT-23-6, 2.5V-28V) driving SOIC-8 P-MOSFET Q3 (AO4407A, LCSC C2841482, 30V 14A, R_DS(on) = 9.5mOhm @ -10V / 13mOhm @ -4.5V <= 15mOhm, Drain on /BATT_POS, Source on /SYS_MAIN_RAIL); upgrade Q1 and Q2 to AO4407A (LCSC C2841482, R_DS(on) <= 13mOhm)
- Decision: Main carrier board CM5 Pin 73 (SD_VDD_Override) open requirement, external connector TVS/ESD clamping (D6-D10, ESD3-ESD5), and front-left USB-C host routing via U9 SL2.1A downstream port 3? -> Disconnect CM5 J1 pin 73 (SD_VDD_Override) from /GND_RET and mark as NC; add 22V 400W SMA surge TVS D6 (SMAJ22A, C383697) on /PD_ENTRY, 24V-tolerant SOD-323 TVS diodes D7-D8 (PESD24VL1BA, C2687132) on /USB1_CC1 and /USB1_CC2, 5V SOD-323 TVS diodes D9-D10 (PESD5V0L1BA, C2827691) on /ACC_PWR_OUT (J13) and /PWR_BUT (J4.24), USBLC6-2SC6 ESD array ESD3 (C2687116) on webcam J7 (/CAM_DP, /CAM_DM, /RAIL_5P0), and 4-channel SOT-23-6 ESD arrays ESD4-ESD5 (SRV05-4, C2836319) on audio FFC J8 (/HP_L, /HP_R, /HS_MIC, /HP_DET) and trackpad FFC J5 (/I2C1_SDA, /I2C1_SCL, /TP_nINT, /TP_nRST); route front-left USB-C data (/USB_OTG_DP, /USB_OTG_DM) to U9 (SL2.1A) downstream port 3 (DP3/DM3 on pins 4/3) while leaving U1 (HUSB238) D+/D- (pins 2/3) and CM5 J1.103/105 unconnected (NC)
- Decision: Main carrier board CM5 PWR_BUT standby pull-up domain, Q1 20V PD gate-source voltage protection, and J6/J12/J13 USB-C daughter-board power/ground link? -> Tie R41 (10 kOhm, C25744) on /PWR_BUT (J1.92) to standby-active /RAIL_5P0 (+5V) instead of switched /RAIL_3P3; upgrade PD input switch Q1 from SOT-23 AO3401A (+/-12V V_GS) to SOIC-8 AO4407A (C16072, 30V 12A, +/-20V V_GS), resize gate bias divider to R3=22k (C25768, /PD_ENTRY to /Q1_GATE) and R4=33k (C25779, /Q1_GATE to /PD_GATE) for V_SG = 8.0V at 20V PD, and add a 10V SOD-323 Zener clamp D5 (BZX384-B10,115, C118044) across Q1 Gate-Source; remove debug signals (/nRPIBOOT, /UART0_TXD, /UART0_RXD) from 12-pin FFC J6 so J6 carries only USB2_DP/DM, USB_OTG_DP/DM, USB1_CC1/CC2, and 6 interleaved /GND_RET pins (P1-P3, P6-P7, P10 = 3.0A return), paired with dedicated 4-pin 1.50mm Molex Pico-Lock headers J12 (/PD_ENTRY 20V/3.25A on P1-P2, /GND_RET on P3-P4, 6.0A/rail) and J13 (/ACC_PWR_OUT 5V/1.5A on P1-P2, /GND_RET on P3-P4, 6.0A/rail, 5040500491 C177235)
- Decision: Main carrier board ES8388 MCLK GPCLK pin assignment, J9 battery connector/fuse/reverse-polarity protection, and 35V X5R MLCC voltage derating? -> Route /I2S_MCLK (U6.1) to CM5 J1.54 (GPIO4 / GPCLK0) and /KB_nINT (U5.24) to J1.46 (GPIO22); upgrade battery header J9 to 6-pin 2.00mm Molex Pico-Lock 2053380006 (LCSC C17652970, 6.5A/contact = 13.0A per 2-pin BATT+/GND rail plus 2x CHG_NTC pins with 82k onboard parallel bias resistor R9 C4142), add series 6A 72V time-delay 1206 fuse F1 (1206TD-6AS, C2838921) and SOIC-8 P-MOSFET Q2 (AO4407A, C16072, biased by R44=100k / R45=47k for V_SG = 6.12V-8.57V across 9.0V-12.6V); upgrade 22uF bulk capacitors C1, C9 (/CHG_SYS_CAP), and C19 (/RAIL_5P0) to 35V X5R 1206 MLCCs (TDK C3216X5R1V226MTJ00E, C342620)
