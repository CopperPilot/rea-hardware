Build a compact AI camera around a Raspberry Pi Compute Module 5: a carrier board exactly the size of the CM5,
the CM5 plugged in underneath, the Raspberry Pi AI Camera screwed on top, and a simple two-part case. The
reference photos are an earlier CopperPilot CM5 camera carrier (same size and idea, different parts and fab) and
the official drawings of the camera and its cable.

**The whole board is fabricated and assembled by Lion Circuits (India), not JLCPCB.** Every soldered part must be
in Lion's live catalogue and in stock (`rea-hw lion-parts check <MPN>`); the BOM is by manufacturer part number.
All parts are surface mount. Through-hole parts only if truly needed, with the reason written down (none are
expected: the USB-A, HDMI and USB-C parts below are surface mount).

## Interfaces (all decided with the owner)
- **USB-C ×1, power and flashing:** GCT USB4105-GF-A (16-pin USB 2.0 receptacle, data pins wired). VBUS is the
  board's 5 V input; CC1/CC2 go to the CM5's own CC1/CC2 pins (the CM5 negotiates 5 V / 5 A from a USB PD supply
  by itself, and runs at 3 A from a laptop or a plain supply). D+/D- go to the CM5's USB 2.0 port (not the two
  USB 3.0 ports), so a laptop can flash the eMMC with rpiboot over this one cable and later use it as a USB network
  link. ESD protection on all of it. Keep the 5 V path short and wide: at 3 A from a laptop the CM5 needs at least
  4.75 V, so the cable, connector and copper may drop no more than about 0.25 V. No switch or fuse in series.
- **USB-A ×2, data:** Würth 629104190121 (USB 2.0 Type-A, horizontal, surface mount). Data from the USB 2.0 pairs
  of the CM5's USB3-0 and USB3-1 ports (USB 2.0 speed by choice: every USB 3.0 Type-A at Lion is through-hole).
  VBUS through current-limited USB power switches (TPS2553 or AP2553 class) enabled by the CM5's VBUS_EN, ESD on
  the data lines.
- **HDMI ×1, full size:** Amphenol 10029449-111RLF, from the CM5's HDMI0, through a TPD12S016PWR (HPD/DDC/CEC level
  shifting, ESD and the 5 V supply to the port).
- **Camera:** Raspberry Pi AI Camera (SC1174, a bought module, Lion stocks it). Board socket: Amphenol
  F32Q-1A7H1-11022, the exact 22-pin 0.5 mm socket a Raspberry Pi 5 uses, wired with the Raspberry Pi 5 22-pin
  camera pinout from a CM5 MIPI port (CSI), so the 22-to-15-pin cable in the camera box fits with its contacts the
  way they face on a Pi 5.
- **Power button:** one momentary surface-mount push button on the CM5's PWR_BUT (short press on/off, hold 5 s to
  force off; plugging in power starts it). No slide switch.
- **BOOT button:** a small surface-mount button on nRPIBOOT behind a pinhole in the case (hold it with a paperclip
  while plugging in USB-C to enter flash mode; it must be low within 2 ms of 5 V rising).
- **Serial console:** test pads for GPIO14/GPIO15 (UART) and GND for boot logs. No GPIO header, no other GPIO.
- **No SD card slot.**

## Compute module
- CM5104016 (4 GB RAM, 16 GB eMMC, Wi-Fi/Bluetooth), a bought module from Lion. Use the real module model and pin
  table from `rea-hw ref cm5`. Mezzanine connectors: two Amphenol 10164227-1001A1RLF (the part Raspberry Pi
  names; 1.5 mm stacking height, which the CM5 datasheet says leaves **no clearance under the CM5**). Each
  connector is its own footprint with its own MPN and placement (Lion places them as two parts: a single
  module footprint covering both would give the pick-and-place file one position for two connectors).
- **Everything except the CM5 side is on the top layer.** The bottom carries only the two CM5 connectors and the
  four CM5 spacers below; nothing on the bottom may stand taller than the 1.5 mm stack, and nothing may poke
  through from the top (no through-hole leads, no screw tips, no nuts).
- **Wi-Fi antenna:** the CM5 datasheet forbids ground planes or metal directly under its PCB antenna and asks for
  a copper-free cut-out of at least 6.5 x 11 mm, ideally 8 x 15 mm. Our board sits right over it: keep an
  8 x 15 mm area over the antenna free of copper on every layer and of parts, at the board edge, facing the case
  edge (plastic), with no metal near it.

## Board
- Exactly the CM5 outline: 55 x 40 mm, rounded corners matching the module (the reference board used 3.0 mm),
  with the CM5's four M2.5 holes (3.5 mm in from the edges).
- 6 layers, 1.6 mm (owner, 3 Nov: 4 layers left 12 slow nets unroutable), Lion Circuits Custom tier with impedance control: 100 ohm differential for HDMI TMDS and the
  camera CSI lanes, 90 ohm for USB, length-matched within each pair per the CM5 datasheet. Lion's limits (from
  the fab profile): 6 mil tracks and gaps, vias at least 0.35 mm drill with 0.152 mm rings.
- Lion only machine-assembles boards of at least 50 x 100 mm, so the fab package includes a 2-up assembly panel
  with rails, tooling holes and fiducials (`rea-hw fab` makes it).
- Fit: the USB-A pair, HDMI, USB-C, the two buttons, the camera socket and the camera all on the top side of a
  55 x 40 mm board with corner screw heads. A workable arrangement: the two USB-A on one long edge, HDMI and USB-C
  on one short edge, the camera socket next to the camera; check it against the real 3D models.

## Camera mounting (study done with the owner; be exact)
- Camera board (Raspberry Pi drawing, AI Camera product brief p.4 and Camera Module 3 drawing; the AI Camera's
  "PCB outline and mounting hole locations are identical to those of Raspberry Pi Camera Module 3"): 25 x 23.862 mm.
  Four Ø2.2 mm holes (M2) with Ø4.75 mm pads, 21 mm apart across and 12.5 mm apart along: centres 2.0 mm in from
  each side and 2.0 mm and 14.5 mm in from the edge opposite the cable socket. Lens Ø5.75 mm, centred across,
  in line with the second hole row (14.5 mm). Overall depth 11.9 mm.
- Its underside (facing our board): the 15-pin cable socket along the far edge, a strip about 7 mm deep and
  **2.6 mm** tall; every other part at most **1.85 mm** (both measured from Raspberry Pi's Camera Module 3 STEP,
  https://datasheets.raspberrypi.com/camera/camera-module-3-step.zip; the AI Camera has no published 3D model and
  its drawing re-uses Camera Module 3's depth figures, so treat these as the best available and keep the margins).
  Front: lens assembly about 7.7-8.3 mm above the camera board.
- **Mounting stack:** four Würth WA-SMSI M2 surface-mount threaded spacers, 3.0 mm (9774030243R, Lion stock; their
  1.4 mm peg sits in a 3.0 mm non-plated hole and never reaches the underside of our 1.6 mm board), a 0.5 mm flat
  M2 washer on each, the camera, and M2 x 4 mm nylon screws (Essentra 50M020040N003, Lion stock: about 1 mm camera
  board + 0.5 mm washer leaves about 2.5 mm of thread inside the 3 mm spacer, the tip never reaching our board). The
  camera underside is therefore 3.5 mm above our top surface.
- **Height zones (enforced by `board.height_zones`, 0.5 mm safety margin agreed with the owner):**
  - `camera_socket_strip`: the camera's socket strip plus 0.5 mm all round: **no parts at all**, with a KiCad rule
    area (keepout, footprints not allowed) on F.Cu over it. Clearance there is 3.5 - 2.6 = 0.9 mm, which must stay
    at least the 0.5 mm margin.
  - `camera_body`: the rest of the camera outline plus 0.5 mm all round: parts at most **1.15 mm** tall
    (3.5 spacer + washer - 1.85 camera parts - 0.5 margin): 0402/0603 passives and thin packages only.
    `allow_refs`: the four camera spacers.
- The AI Camera's purchased model (`case/purchased/ai_camera.stl`) is built from these numbers on the cautious side:
  the whole underside as a 1.85 mm slab plus the 2.6 mm socket strip, so the 3D collision checks use the worst
  case. Its pair floor with the PCBA is 0.5 mm.
- An assembly check on the first unit (write it into the assembly notes and the pending list): the camera sits on
  all four spacers without rocking, and a 0.5 mm feeler gauge slides under the socket strip.

## Camera cable (owner's choice: the official cable from the camera box)
- The Raspberry Pi 22-pin (0.5 mm) to 15-pin (1 mm) cable that comes with the AI Camera, **200 mm** long, 16 mm wide
  at the camera end: `cables` entry kind fpc, `pins: 22`, `pitch_mm: 0.5` at our socket and `pins_b: 15`,
  `pitch_b_mm: 1.0` at the camera, `min_bend_radius_mm: 3.0`.
- The spare length (about 17 cm) is modelled as it really lies: smooth loops, never a crease, never a sharp
  90-degree turn, every bend at least 3 mm radius, curvature changing gradually, and never turning sideways in the
  ribbon's own plane (a flat cable only bends across its width). The route must lay out the full 200 mm
  (`integration.cables` checks all of this). Give it a pocket or channel in the front half of the case beside the
  camera, with room for the loops and nothing sharp near it.

## Case
- Basic FDM case around the device: a **front** half and a **back** half that **clip into each other** (snap fits
  sized for FDM). Front: the camera's lens window (aim the camera straight out of the front face), the power button
  reachable, the BOOT pinhole, the cable pocket. Back: M2.5 heat-set inserts for the four CM5 screws, and vents over
  the CM5 (it sits against the back half and needs airflow).
- Openings at the exact connector mouths: USB-C, both USB-A, HDMI.
- CM5 mounting: four plain (unthreaded) 1.5 mm Würth WA-SMST surface-mount spacers on our bottom side at the CM5
  holes (9774015960R, Lion stock) fill the 1.5 mm gap; M2.5 screws (about 8 mm) go from our top through the board,
  spacer and CM5 into the back half's inserts. The screw heads on our top need a small clear area at each corner.
- Bought outside Lion (agreed): the flat M2 washers, the M2.5 screws, the heat-set inserts and the printed case.

## Software (not built here, record it as pending)
Flash Raspberry Pi OS with rpiboot / Raspberry Pi Imager over the USB-C port (hold BOOT while plugging in);
`dtparam=ant1` for the CM5's PCB antenna; the AI Camera works with the standard IMX500 overlay.

Open items to carry into the release notes: AI Camera dimensions unverified against a real unit; Lion to confirm
final assembly (fitting the CM5 and camera, the case); impedance stack-up to be confirmed with Lion's quote.
