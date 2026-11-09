- **Go to 6 layers** (owner, 3 Nov). On 4 layers only F.Cu and B.Cu could carry signals (In1 GND, In2 the +5 V/+3V3
  planes), B.Cu is mostly taken by the two CM5 connectors and spacers, and 12 slow nets stayed unrouted for three
  sessions (HDMI0_HOTPLUG, HDMI0_CONN_CEC, HDMI0_CONN_SCL, CC1, CC2, CAM_GPIO0, CAM_GPIO1, SCL0, PWR_BUT,
  UART0_RXD and their pull-ups).
- The board is now **6 layers, 1.6 mm, Lion Circuits Custom tier with impedance control**, on Lion's published 6-layer
  1.6 mm stack-up. Use F.Cu signal / In1 GND / In2 signal / In3 power (+5 V, +3V3) / In4 GND / B.Cu signal, or a
  better order if the datasheets call for it, as long as every high-speed pair (HDMI TMDS, CSI, USB) runs next to
  an unbroken GND plane and never crosses a split or a plane edge.
- Recompute the 100 ohm (HDMI, CSI) and 90 ohm (USB) differential widths and gaps for the new stack-up and update the
  net classes. Keep the existing placement where the camera changes below allow, and every high-speed route that
  still meets the new impedance and reference rules; route the slow nets on In2.
- The 8 x 15 mm CM5 antenna keepout covers **all six** copper layers.
- Update the spec (board layers, stack-up, keepout layers, requirement R1's "4 layers" text), the fab package and the
  Lion BOM/CPL notes to 6 layers.

**The camera, its socket and its cable change (owner, 3 Nov, after checking the AI Camera product brief p.4 and the
board).** The last model fed the camera's 16 mm ribbon into its 15-pin socket along the socket's length, left J5
backwards, and could not reach the camera: J5's mouth faced the USB-C protection parts and J1 6 mm away. Redo it like
this:

- **The camera model is fixed: use `rea_hardware.parts.ai_camera(center, z_underside, rot_deg)`** (built from the
  product brief p.4: 25 x 23.862 mm board, 1.12 mm thick; Ø2.2 mm holes 21 x 12.5 mm apart; lens Ø5.75 mm on the
  second hole row; 15-pin 1.0 mm socket 19.61 mm wide, 5.71 mm deep, 2.75 mm below the board, centred on the cable
  edge; 11.9 mm overall; field of view 66.3 x 52.3 deg ±3). Export its `.solid` as `case/purchased/ai_camera.stl`,
  copy `.purchased_fields()` (box, the J_CAM connector with mouth, long axis, contact face and pin 1, and the lens)
  into the `ai_camera` entry, and take the spacer positions from `.holes` and the zones from `.socket_rect` and
  `.outline_rect`. Do not draw your own camera.
- **Turn the camera 90 deg: `rot_deg=90`**, so its cable leaves through the camera's right edge (+x). Images come out
  portrait (rotated in software); the owner accepts that. Keep the camera clear of the antenna zone (x 0-8 mm); a
  centre near board (20.43, 15.7) mm, i.e. world (20.43, -15.7), puts its board at x 8.5-32.3.
- **Fold-under:** the camera stands on **four Würth 9774080243R M2 x 8 mm SMT spacers** (Lion stock) with flat M2
  washers, and the ribbon leaves the camera heading +x, makes **one 180 deg U-turn of at least 3 mm radius** to the
  right of the camera, and runs back -x **under the camera** into J5. The U-turn needs the two ribbon levels at least
  6 mm apart: camera ribbon centre (camera underside - 1.375 mm) minus J5's ribbon height (read the slot height off
  J5's 3D model; it is 2.71 mm tall). With one 0.5 mm washer per spacer the camera underside is at 10.1 mm and that is
  about 0.2 mm short; use two washers (underside 10.6 mm) or whatever the real slot height needs, and check the M2 x
  4 mm nylon screws (Essentra 50M020040N003) still engage at least 1.8 mm of thread. Keep the U-turn's outer edge
  clear of D1/D4-D6/C1/C4, J1 and J4 (about x <= 44 mm) and of the case.
- **J5 becomes Amphenol SFW15R-1STE1LF** (15-pin 1.0 mm right-angle FFC socket, **bottom contact**, LCSC C3168538,
  Lion stock; the same family Raspberry Pi uses for its 15-pin camera connector). It sits **under the camera**, its
  mouth facing +x towards the U-turn and its long axis along y, placed so that the route lays out the whole 50 mm
  cable (roughly 15-20 mm left of the U-turn; the bottom run under the camera takes up the length). Its contacts are
  on the bottom because the U-turn turns the ribbon over (the camera's socket has its contacts towards the camera
  board, i.e. up). **Pin 1 must sit on the same edge of the ribbon as the camera's pin 1** (Raspberry Pi: holding the
  camera lens-down with its connector to your right, pin 1 is the pin nearest you; with `rot_deg=90` that is the
  world +y end, towards the board's top edge). `integration.cables` checks both the contact faces and pin 1.
- **Pinout: the camera's own 15-pin, 2-lane standard, on CM5 camera port 0, exactly as the CM5 IO board's CAM/DISP 0**
  (the last board mixed port 1's lanes with port 0's I2C and enable, so the stock driver would have looked on the
  wrong bus; the AI Camera also loads its firmware over I2C): 1 GND, 2 MIPI0_D0_N, 3 MIPI0_D0_P, 4 GND, 5 MIPI0_D1_N,
  6 MIPI0_D1_P, 7 GND, 8 MIPI0_C_N, 9 MIPI0_C_P, 10 GND, 11 CAM_GPIO0 (camera power enable), 12 CAM_GPIO1, 13 SCL0,
  14 SDA0, 15 +3V3. MIPI1 and MIPI0 lanes 2-3 are unused. Keep 100 ohm differential on the three CSI pairs on the new
  stack-up, length-matched per the CM5 datasheet. Check the I2C pull-ups against the CM5 datasheet and the IO board
  (do not double them up). Software note: `dtoverlay=imx500,cam0`.
- **Cable: Würth 686615050001** (15-way, 1.0 mm, 50 mm ±3, contacts on the **same** side, 16 mm wide, 10 mm stiffeners
  with 5 mm contact strips, 0.3 mm thick at the contacts; Lion stock). Replace the 200 mm 22-to-15 cable everywhere
  (spec `cables`, BOM, notes): `kind: ffc`, `pins: 15`, `pitch_mm: 1.0`, no `pins_b`, `length_mm: 50`,
  `width_mm: 16`, `min_bend_radius_mm: 3.0`, `stiff_end_mm`: the stiffener outside each socket measured from the
  connector point (about 6 mm; for J5 add the distance from its footprint centre to its mouth), `contacts: same`,
  J5's end `contacts_face: [0, 0, -1]`. Model the route as it lies: straight out of each socket for the stiffener, the
  U-turn as an arc, the rest under the camera; it must not touch any part across its whole 16 mm width.
- **Height zones** from the new heights, with the agreed 0.5 mm margin: under the camera's socket strip parts may
  reach (camera underside - 2.75) - 1.6 - 0.5 mm, under the rest of the camera (underside - 1.85) - 1.6 - 0.5 mm,
  except J5 and the ribbon, which the cable checks cover. Drop the old "no parts at all" rule area under the socket
  strip. Parts under the ribbon's bottom run must clear it (0402/0603 do); move anything taller, and move SW1 and its
  case plunger out of the ribbon's band (the U-turn now runs through its current spot).
- **Case:** the front half grows by about 5.5 mm (the lens front moves from z 14.4 to about z 19.75, our board's top
  face being z 1.6). The lens window must clear the whole field of view plus tolerance from the lens front
  (`integration.camera_view`; the image's horizontal runs along y now). Leave room for the U-turn and keep nothing
  sharp near it.
- **Assembly notes and pending checks:** plug the cable into the camera first, close J5's latch with the camera
  lifted, then fold the U-turn and screw the camera down; before first power, check with a meter that J5 pin 15
  (+3V3) reaches camera pin 15 and J5 pin 1 reaches camera pin 1; the camera sits on all four spacers without rocking.
- Update requirement R6 and every note that mentions the 3.0 mm spacers, the 200 mm cable, the 22-pin socket or the
  1.15 mm height limit.
