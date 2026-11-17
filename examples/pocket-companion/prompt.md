Build a pocket LTE companion device that looks and works like the one in these photos. It is a small,
near-square slab, about half the size of a phone: a 3-inch square touchscreen on the front, a single rear camera
with a selfie mirror next to it, and no front camera. You carry it instead of your phone, with calls, texts, maps,
music, rideshare and a camera, and nothing else.

The brand in the photos must never appear on the design: no name, logo or wordmark on the silkscreen, the case or
the docs. The brand gate enforces this; refer to it only as "the reference". The appendix at the end of this brief lists everything published about the reference, with a source for each
fact: the FCC filing, the maker's site, press and videos. Read it first. The six reference plates are captioned:
- `01_front`: the front;
- `02_rear`: the rear;
- `03_edges`: every edge and key;
- `04_scale`: dimensions, plus the FCC antenna-location sketch;
- `05_internals`: the reference's real main board;
- `06_ui`: what the product does.

Every judge and fidelity check compares the renders against these plates.

Orientation used everywhere below: **front view, portrait, USB-C edge at the bottom.** "Left" and "right" are as
seen from the front. Every part must be real and assemblable by JLCPCB/LCSC. The cellular module and bought
modules (display, camera, battery, antennas, speaker, motor) may be consigned or bought parts.

## How to work in the scope stage (owner, after i1's first two scope turns wrote no spec)
The first two scope sessions spent 2 h 15 min on research and never wrote `rea/spec.yaml`. Write the contract
first and refine it afterwards:
1. **Within your first 20 minutes, write a complete `rea/spec.yaml`** from this brief's decisions (size, keys,
   features, construction) and the measurements already in `build/rea/measure-*.json`. Then run
   `rea-hw gates . --only spec.valid,brand.clean,sourcing.bom` and fix it until it passes. A part you have not
   confirmed yet gets a provisional choice and a `decisions` entry; it does not hold up the spec.
2. **Reuse the research already in the workspace; do not download it again:**
   - `.copperpilot/scratch/research_display_cam/`: the LT031MDZ4000 3.1 in square MIPI panel (drawing, pinout,
     adapter schematic), the e-CAM130 13 MP AF camera datasheet and convex-mirror vendor pages.
   - `.copperpilot/scratch/research_ant_bat_sc200e/`: the SC200E spec V15 and hardware design, FPC antennas
     (Taoglas FXP/FXUB, Molex 2066400001), the NFC antenna ANFCA-3225, vibration motors (VG0832, VC0825) and
     1511/1609 speaker boxes.
   - `build/rea/sc200e_ref/`, `build/rea/lcsc_probe/`, plus the antenna catalogues and crops in `build/rea/`.
3. If a number is still missing after one look, take the datasheet's typical value or the drawing's nominal,
   write it down in `decisions` with the reason, and move on. Do not keep searching.

## Size and look (owner: same size, at most 10% growth)
- **Outline: 68 mm wide x 76 mm tall x about 13.5 mm thick.** These come from the FCC SAR sketch (76 x 68 mm),
  a frame measured against an iPhone mini (68.6 x 76.2 mm) and the maker's "0.5 in". The target weight is about 100 g.
  - Grow only if real parts cannot fit, and never by more than 10% on any axis (at most 74.8 x 83.6 x 14.9 mm).
  - Record any growth, and the part that forced it, in `decisions`.
- **Plan shape:** a rounded square with about 8 mm corner radii. The back is flat and rolls into the sides with a
  large edge radius (about 4 mm). The front is one flat black cover glass, edge to edge, sitting in a thin shell lip.
- **Front:**
  - The display's active area is about 56 x 56 mm, centred left-right.
  - Bezels are about 6.5 mm at the sides, 7 mm at the top and a 13 mm chin at the bottom.
  - A centred earpiece/speaker slot (about 12 x 1 mm) sits in the top bezel, about 3 mm below the top edge.
- **Rear:**
  - A raised, glossy black stadium-shaped camera window (about 25 x 12.5 mm) sits at the **top-left as seen from
    the back**. It holds two circles: the outer one is a **convex selfie mirror**, the inner one is the camera lens.
  - The LED flash (about 2.5 mm, amber-tinted diffuser) sits just right of it, seen from the back.
  - Leave the reference's debossed logo out; the rear is plain.
- **Edges and keys** (all real switches the device reads):
  - **Left edge:**
    - a split volume rocker (vol+ above vol-) in the upper half, about 22 mm long overall;
    - a small square camera shutter key (about 4 x 4 mm) in the lower part.
  - **Right edge:** the power key in the upper half. It is the module's PWRKEY: long press powers on or off.
  - **Top edge:** a short home key (tap goes home, hold opens quick settings).
  - **Bottom edge:**
    - USB-C centred;
    - a microphone hole just right of it;
    - nothing else.
  - **Nano-SIM + microSD tray:** on the right edge, lower half. This is a deviation from the reference, which
    ships eSIM-only. Record it in `decisions`.
- **Colour:** matte cream (about RAL 9001); the glass and the camera window are black.

## What it does (decided with the owner)
- **Android LTE smart module, not a chip-down SoC: Quectel SC200E-NA** (the North-America variant). It has LTE
  Cat 4, Wi-Fi 5 at 2.4 and 5 GHz, Bluetooth 5 and GNSS, and runs Android.
  - Its symbol, footprint and pin table are a verified part (`rea-hw ref sc200e`, from the SC200E-NA hardware
    design filed with the FCC). Use them; never hand-draw the module.
  - It is not stocked at JLCPCB; mark it consigned.
  - US bands are needed for T-Mobile (B2/4/5/12/66/71). Confirm the SC200E-NA's band list from Quectel's datasheet
    and record it in `decisions`. If B71 is missing, record that as a coverage risk; do not swap modules.
  - Choose the RAM/eMMC ordering code: the largest available, with 3 GB / 32 GB preferred.
- **Display:** a bought 3.0-3.1 in **square** IPS TFT with capacitive touch:
  - 480 x 480 or 720 x 720;
  - MIPI-DSI to the module's DSI port;
  - its touch controller on the panel flex (I2C + INT + RST);
  - a backlight driver on our board if the panel needs one.
  Pick a real panel with a datasheet drawing (outline, active area, thickness, FPC position and pinout), build its
  mechanical model from that drawing, and wire the FPC exactly to its pin table. Its cover glass (or a separate
  0.7 mm cover glass bonded over it) is the front face, with a black border print that forms the bezels and the
  earpiece slot opening.
- **Rear camera:** a bought 13 MP autofocus MIPI-CSI camera module (2- or 4-lane) on the module's main camera
  port, through its FPC/BTB connector. Behind it go:
  - an LED flash with its driver;
  - a bought **convex mirror disc** (about 8-10 mm) in the outer circle of the camera window.
  There is no front camera.
- **Audio:**
  - one speaker box behind the top slot, working as earpiece and loudspeaker (loud, like the reference), driven by
    a class-D amplifier from the module's audio output;
  - one bottom-port MEMS microphone at the bottom-edge hole.
  Headphones are Bluetooth or USB-C; there is no 3.5 mm jack.
- **Haptics:** a vibration motor (coin ERM or LRA) with its driver or transistor.
- **Sensors:** a 6-axis IMU (accelerometer + gyro) on I2C for screen rotation and activity tracking.
- **NFC:** an NFC controller (NXP PN7160 class, I2C) with a flex coil on the inside of the back, below the camera
  window. The reference has NFC (FCC); it reads passes and cards.
- **Power:**
  - a single-cell Li-ion pouch, **3.87 V class, about 1500 mAh** (the reference's 5.8 Wh), with protection
    board and NTC, on a connector;
  - charging through USB-C at 5 V / 2 A (the module's charger, or a dedicated charger if the module's cannot do
    2 A), with VBUS surge and ESD protection;
  - USB 2.0 data to the module, so Android can be flashed over the same port;
  - 5.1 kOhm CC pull-downs (sink only).
- **Antennas:** bought FPC antennas on the inside of the plastic shell, each on a U.FL lead or spring contact, with
  pi matching networks placed for tuning:
  - LTE main **along the bottom edge** (the reference's 77 x 16 mm main antenna sits there);
  - LTE diversity along the top edge;
  - Wi-Fi/BT at a top corner;
  - GNSS at the other top corner.
  Keep them away from the battery, the display's metal frame and the shield cans.
- **Debug:** test pads for the module's debug UART, USB_BOOT/force-download and GND, reachable with the back off.

## Construction (decided)
- **Boards:** one main board covering most of the footprint, like the reference (`05_internals`):
  - the module, power, SIM/microSD, USB-C, audio, keys, IMU, NFC and the antenna feeds;
  - the side keys are side-actuated SMD tactile switches at the board edge, under printed key caps.
  The display and camera FPCs plug into board-to-board or FPC connectors on it. If the keys or USB-C cannot reach
  the edges from one board, a small flex or sub-board is allowed; show every cable and flex in the build video.
- **Board build:** JLCPCB. Choose 6 layers at 1.0 mm or thinner, with impedance control for MIPI (100 ohm
  differential), USB (90 ohm) and the RF feeds (50 ohm), unless the routing needs more. Put shield cans over the
  module area and the RF matching if the module datasheet asks for them.
- **Stack (front to back), to total about 13.5 mm:**
  1. cover glass and display;
  2. a printed mid-frame holding the display and the board;
  3. the main board, with parts on the side away from the display where possible;
  4. the battery, beside or behind the board;
  5. the rear shell.
  Write the real thickness budget in `decisions`.
- **Enclosure: JLC3DP SLA resin** (owner):
  - a rear shell carrying the side walls, key caps, port openings and the camera window;
  - a front frame/lip that captures the cover glass.
  They close with snap fits plus 2-4 small screws under the back's edge. The key caps are separate printed parts,
  retained so they cannot fall out. The camera window is a separate black acrylic or glass part.
  - Minimum wall is 1.2 mm.
  - Openings sit at the exact connector mouths and key positions (`mech.openings`).
  - The shell is plastic everywhere the antennas look out.

Record these bring-up risks in `decisions`:
- Android bring-up (device tree, display panel init, camera tuning, launcher) is a software task not done here.
- The module and the display are consigned or bought outside JLCPCB.
- The antennas need tuning on the built device; the matching networks are placed for it.
- US carrier certification (PTCRB/FCC) applies to the finished device even with a pre-certified module.

---

# Appendix: public-source facts about the reference

(Brand names are withheld. The confidence tags and image names refer to the reference plates.)

Compiled 14 Nov 2026 from the maker's site, the FCC filing, launch press and four hands-on videos. This is the
**reference** we are redesigning, not our design. Our design must never carry the reference's name, logo or
wordmark.

**Confidence tags**
- **[FCC]**: the public FCC exhibits for FCC ID **(on file)**. Grantee the maker; model (withheld);
  granted 2026-09-08; tested by Shenzhen NTEK.
- **[O]**: the maker's own site.
- **[P]**: trade press.
- **[V]**: seen in a hands-on video (keyframe named).
- **[I]**: inferred or measured by us from photos, with the derivation given.

The FCC external photos, internal photos and user manual are under short-term confidentiality until
**2027-03-07**. Download them again then; they will settle every item marked [I] below.

## At a glance

| Item | Value | Source |
|---|---|---|
| Form | Near-square slab with soft rounded edges and corners; matte polycarbonate (100% recycled) | [O][V] |
| Outline | **76 mm tall x 68 mm wide** (portrait, USB-C at the bottom) | [FCC] SAR report p.61; [I] 68.6 x 76.2 mm vs a 131.5 x 64.2 mm phone |
| Thickness | **About 13.5 mm** (12.7-15.5 mm) | [O] "0.5 in"; [I] from the USB-C opening |
| Weight | 99 g | [O] |
| Colours | Cream (hero), mint/sage, light grey | [O][P] |
| Display | 3.0 in square TFT LCD, capacitive touch; active area about 56 x 56 mm | [O]; [I] |
| Bezels (front glass) | About 6.5 mm at the sides, 7 mm at the top, 13 mm chin at the bottom; one flat black glass over the whole front | [I] |
| SoC | an Arm SoC vendor (marked "vendor / ARM"; part number illegible), chip-down under a shield can | [FCC] ANT report p.16 photo; GNSS test app is the SoC vendor's GNSS |
| Memory | 6 GB RAM, 128 GB storage | [O] |
| OS | Custom launcher on Android; no app store; OTA over Wi-Fi | [O][P] |
| Cellular | LTE B2/4/5/7/12/13/17/25/26/41/66/71, WCDMA B2/4/5, GSM 850/1900; no 5G; about 24-25.5 dBm | [FCC] |
| SIM | Sold as eSIM-only on a US carrier; the board photo shows a **nano-SIM tray** | [O]; [FCC] photo |
| Wi-Fi | 802.11 a/b/g/n/ac, 2.4 + 5 GHz (up to 80 MHz), 1 antenna | [FCC] |
| Bluetooth | Classic + BLE (version not stated) | [FCC] |
| GNSS | GPS, GLONASS, BeiDou, Galileo, QZSS | [FCC] |
| NFC | 13.56 MHz reader, 18-40 mm read range | [FCC] |
| Antennas | Flexible-PCB (FPC) antennas: LTE main (about 77 x 16 mm) **along the bottom edge**, LTE diversity, Wi-Fi/BT + GPS **at a top corner**; gain -0.88 to +1.11 dBi | [FCC] SAR p.61, ANT report |
| Battery | 3.87 V, 1500 mAh, 5.805 Wh Li-ion, internal | [FCC] |
| Charging | USB-C, 5 V / 2 A | [FCC] |
| Battery life | "Full day" [O]; the product page also says 1-2 days; a reviewer reports 2-3 days | [O][P] |
| SAR | Body-worn only, 5 mm; highest 1.107 W/kg (LTE B5, back) | [FCC] |
| Rear camera | 13 MP ultrawide; LED flash (amber dot) | [O][V] |
| Front camera | **None.** A convex mirror sits in the camera pill for framing selfies | [O][V] |
| Audio | One loud speaker (reviewer); earpiece slot in the top bezel; mic hole on the bottom edge; USB-C audio + Bluetooth headphones; **no 3.5 mm jack** | [O][V] |
| Haptics | Vibration motor (pad labelled on the board) | [FCC] photo |
| Sensors | Accelerometer implied (activity tracking, rotation); no others published | [I] |
| Water resistance | None stated | - |
| Main board | "E5U8_MAIN_PCB_V1.0" with a notch and a cut-out in the outline; ODM project "A26-4G" (antenna vendor's docs) | [FCC] |
| Price | $448 + $15/$25/$35 monthly plan | [O] |

## Every external feature

Orientation: **front view, portrait, USB-C edge at the bottom.** "Left" and "right" are as seen from the front.
Evidence images are in `reference/plates/` and `reference/video-keyframes/`.

| # | Feature | Where | Size / notes | Evidence | Confidence |
|---|---|---|---|---|---|
| F1 | Display + touch | Front, centred left-right, pushed toward the top | Active area about 56 x 56 mm, corner radius about 3 mm; flat glass edge to edge | plates/01_front, v2_t532s | high |
| F2 | Earpiece / speaker slot | Front top bezel, centred | Slot about 12 x 1 mm, about 3 mm below the top edge | plates/01_front (yanko_0) | high |
| F3 | Chin | Front bottom bezel | About 13 mm tall, plain black | plates/01_front | high |
| F4 | Volume rocker (split, two keys) | Left edge, upper half | About 22 mm long overall, flush pill keys | plates/03_edges | medium-high |
| F5 | Camera shutter key | Left edge, lower part | Small square key (about 4 x 4 mm) with a centre dot; also launches the camera | plates/03_edges (v3_t175s) | medium |
| F6 | Power key | Right edge, upper half | Short pill key | front render; reviewer narration; "POW" board pad | medium |
| F7 | Home key | Top edge (tap = home, hold = quick settings) | Short pill key | v1_t01s, v3_t240s/t244s | medium |
| F8 | USB-C | Bottom edge, centred | Standard receptacle (8.94 x 3.2 mm opening) | v3_t178s | high |
| F9 | Microphone hole | Bottom edge, right of the USB-C | About 1 x 0.6 mm slot | v3_t178s, yanko_0 | high |
| F10 | Camera pill | Rear, top-left **as seen from the back** (top-right behind the display) | About 25 x 12.5 mm black glossy stadium, slightly raised; outer circle = convex mirror, inner circle = 13 MP lens | plates/02_rear | high |
| F11 | Flash LED | Rear, just right of the pill (seen from the back) | About 2.5 mm amber dot | plates/02_rear | high |
| F12 | Logo | Rear, debossed (bottom right or bottom centre) | **Excluded**: no brand marks on our design | plates/02_rear | n/a |
| F13 | Shell | All round | Matte cream PC; the back is flat with large-radius edge rolls (about 4 mm); corner radius about 8 mm in plan | all | medium |

Not seen anywhere: lanyard point, notification LED, SIM tray opening (retail units are eSIM-only), loudspeaker
grille separate from the earpiece slot.

## Inside (what the FCC photos show)

- One main board covers most of the footprint. A shield can (with a heat-spreader pad) sits over the SoC +
  memory, and two more cans cover the RF/PMIC.
- The nano-SIM socket is in one corner and USB-C is centred on one edge, with debug UART test points (TX/RX)
  beside the SIM.
- Pads are labelled POW, HOME, GND and KL0/KL1 (keys), plus pads for the motor and speaker.
- The outline has a notch on one edge and a lower cut-out (probably for the speaker box or motor).
- Battery: a 1500 mAh pouch stacked behind the display, beside or under the board.
- Antennas: FPC types on the inside of the plastic shell. LTE main along the bottom edge, Wi-Fi/BT/GPS at a top
  corner.

## Software features (for the bring-up notes; not built by the hardware run)

- Calls (contacts only) and SMS with a swipe keyboard and voice typing.
- Maps with turn-by-turn navigation, rideshare, music streaming, audiobooks and activity tracking.
- Location sharing.
- Camera: photo, video and a QR scanner. Photos sync to the cloud and are not browsable on the device.
- Notes and a voice recorder, weather, clock, passes, flashlight, hotspot and quick settings.
- Setup is done by scanning a QR code with your main phone.

## Gaps to close in March 2027 (FCC confidentiality ends 2027-03-07)

Exact SoC part number; display panel and resolution; camera sensor; speaker size; motor type; button
mechanisms; internal stack-up and thickness breakdown; battery dimensions.

