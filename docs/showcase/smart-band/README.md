# Smart band (puck, clasp frame, loop band, slide-on charger)

> Build a screenless smart band like the one in these photos that tracks heart rate and activity and syncs to my
phone.

Reference: the photos show a WHOOP 5.0 / MG-class band. Use it for its size and how it is worn. Its brand name and
logo must never appear in the design (the brand gate enforces this).

- **Size:** the sensor puck is about 34.7 x 24 x 10.6 mm (L x W x H), from third-party spec sites; a published
  sheet was not found. Keep the puck within about 1 mm of that, and gently curved to the wrist. The band is about
  as wide as the puck.
- **Three separate things, as in the reference:**
  1. **The puck**: the sealed electronics (optical heart-rate and SpO2 sensor window facing the wrist, IMU, BLE
     SoC, LiPo, haptics). No buttons and no USB port: the reference has none. Taps on the puck are read by the
     IMU.
  2. **The clasp frame**: a rigid frame on the band that the puck slides into along its length until it clicks,
     with the band's woven top surface over it and a small brand-free mark on the clasp below the puck.
  3. **The band**: a woven knit loop. One end is fixed to the frame; the free end comes round the wrist and hooks
     itself back onto the frame (a self-closing hook). You put it on by pulling the top strap up off the bottom
     strap (it unhooks), sliding the band over your hand, sensor facing the wrist, then lifting the free end back
     onto the frame, where it reattaches itself. The loop must close on wrists from 140 to 200 mm.
- **Charging:** the puck has charging contacts only. A separate charger (a bought accessory) slides onto the puck
  while it is worn and mates with those contacts. Model the charger and show it sliding on at the end.
- **Build order:** the puck first, then the clasp frame around it (the puck slides in), then the band attached
  around a wrist, then the charger slid on.

## Inputs

![band_hero](inputs/band_hero.jpg) ![band_module_closeup](inputs/band_module_closeup.jpg)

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

## Owner feedback on run i6, and where run i7 stands

**Measured on this build, re-checked independently on a copy with the v64 gates:** 33 pass, 4 warn, 0 fail. The
independent judge scored it 8/10.

| Owner feedback on i6 | i7 |
|---|---|
| Too wide; doesn't look like the reference (WHOOP 5.0 class) | Puck footprint **24.0 x 34.7 mm** (`fidelity.dims`); thickness is held to the 10.6 mm envelope |
| No real puck / band / mechanism | Separate parts: **puck** (top cover with charging contacts, PCB, bottom shell, sensor window), **clasp frame** the puck slides into, **closed loop band** (`integration.band`: closed loop, wrist fits, sensor faces the wrist) |
| Build order: puck first, then the band | Assembly and video: puck, then frame, then band round the wrist, then charger |
| Charging | Raised charging contacts J1 through the puck top; the **bought slide-on charger** (a solid pack, 57% fill) touches them (0.02 mm) |

**Still different from the reference:**
- **The charger is shown slid on in the assembled renders.** It adds a stepped block over the clasp, so the iso view
  looks bulkier than the photo, which has no charger.
- **The band is a rigid grooved ring.** The reference has a soft woven strap, and its self-closing hook is not
  visible.
- The frame side rails are not metallic.
- 4 P1 review findings remain (warnings).

**How long it took, honestly.** About 27 h of wall clock over seven runs (v42, then resumes on v50, v57, v58, v61,
v63 and v64). This showcase's own "Run" line below covers only the last resume.
- **10.6 h on v42**, with uncapped turns: one board turn alone ran 5.7 h.
- **About 9 h on v50.** The board agent stalled hand-writing its own router; `rea-hw route` and the stall rule
  (v57) followed.
- **Four gate fixes**, after the agents found four ways to pass the charger check without a real charger:
  - emptying the contacts field (v58);
  - a printed stand-in clip (v61);
  - a later board fix shortening the contacts (v63);
  - a wire-frame charger model (v64).

## Run

- Pipeline v64, label `i7-v64-resume`, agent `copper-pilot`, status **pass**, wall clock **73.3 min**, zero human messages.
  - scope: 0.0 min, 0 agent turns, verdict PASS
  - electrical: 0.0 min, 1 agent turns, verdict PASS
  - mechanical: 0.0 min, 0 agent turns, verdict PASS (resumed)
  - integration: 35.6 min, 1 agent turns, verdict PASS
  - package: 0.5 min, 0 agent turns, verdict ?
  - judge: 35.3 min, 2 agent turns, verdict PASS
  - final: 1.6 min, 0 agent turns, verdict PASS
- Gates: **PASS** {'PASS': 33, 'WARN': 4, 'FAIL': 0, 'ERROR': 0, 'SKIP': 0}
- Independent fidelity judge: **8/10** (form 8); top differences: In the assembled front and isometric renders, the slide_charger accessory sits atop the upper two-thirds of the clasp frame as a bulky stepped two-tier block, obscuring the flush bare-band profile shown in the reference photos.; The slide_charger top (+Y) edge exhibits an unrefined rectangular notch and exposed snap-bridge geometry where the upper ridge meets the northern face.; The clasp frame side bolster rails have the same dark matte appearance as the woven top panel rather than the higher-contrast metallic frame rails visible in the reference photos.

## Design summary

- Screenless optical HR/SpO2 and activity tracking smart band with slide-in sensor puck, rigid clasp frame, self-closing woven knit loop strap, and slide-on charger
- MCU: NRF52832-QFAA-R (LCSC C77540)
- Power: Slide-on charger 5 V via J1 charging contacts -> MCP73831T-2ACI/OT 1S LiPo charger (100 mA) + 80 mAh 3.7 V LiPo cell (J2) -> XC6206P332MR-G 3.3 V LDO and XC6206P182MR 1.8 V LDO
- Board: 20.0 x 30.0 mm, 2 layers, jlcpcb
- Envelope: 24.0 x 34.7 x 10.6 mm
- Decision: BLE SoC selection and flashing path? -> NRF52832-QFAA-R (C77540) flashed via SWD (SWDIO pin 26, SWDCLK pin 25, VDD, GND)
- Decision: Power path and voltage limits check? -> 5.0 V slide-on charger -> J1 -> MCP73831T-2ACI/OT (Vin max 6.0 V, Vreg 4.2 V, Ichg 100 mA via Rprog=10k) -> 1S LiPo (3.0-4.2 V) -> XC6206P332MR-G (Vin max 6.0 V, Vout 3.3 V, 200 mA) and XC6206P182MR (Vin max 6.0 V, Vout 1.8 V, 200 mA)
