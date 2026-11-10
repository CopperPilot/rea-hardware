Build tethered VR glasses that look and work like the ones in these photos. They come as two units joined by one
detachable cable:
- **The glasses:** a slim wrap-around visor with a dark glossy front, thin temple arms, nose pads and no head strap.
- **The puck:** a phone-sized compute and battery unit clipped to a pocket or belt.

The brand in the photos must never appear on the design: no name, logo or wordmark anywhere. The brand gate
enforces this. The look is original: keep the form (visor, arms, tethered puck), not the brand's styling details.

**The priority is the form factor.** Every sensor below must fit inside the visor and arms shown in the photos.
The glasses must look like large sunglasses when worn, not like a headset. Cost does not matter: pick the smallest
parts, the densest boards (rigid-flex, HDI, fine-pitch BGA) and custom cables wherever they help it fit. Record
any place where real parts force the glasses to grow, and the part that forced it, in `decisions`.

**What it does (all decided with the owner):**
- **Displays and optics.** One micro-OLED panel per eye: the SeeYA SY103WAM01, 1.03 in, 2560 x 2560. It takes
  MIPI DSI (1 or 2 ports, 4 or 8 lanes) on an 81-pin FPC, has a built-in DSC 1.1 decoder and a 1.33x upscaler,
  and accepts a 1920 x 1920 input. Each panel sits behind a pancake lens (about 90 deg field of view, 12 mm eye
  relief). The panel-and-lens pairs are bought and fitted at final assembly.
  - **IPD:** each eyepiece slides by hand, independently, so the lens centres span 56 to 70 mm. Use a real slide
    with detents, and a flex service loop so the panel FPC follows the slide.
- **Video path: one eye per display output.** Qualcomm's QCS6490 runs two displays at once, DSI plus
  DisplayPort, single-stream. Each eye runs at 1920 x 1920 at 60 Hz.
  - **Eye A:** the Tachyon's USB-C DisplayPort Alt Mode, 2 lanes, goes over the tether to a DP-to-MIPI-DSI bridge
    in the glasses (Lontium LT7911UXC, LCSC C5310989, or a smaller equivalent you can source), then to the panel.
  - **Eye B:** the Tachyon's DSI goes to a TI SN65DSI86 (DSI to eDP) in the puck, then over the tether as 2-lane
    eDP to the same kind of bridge in the glasses, then to the panel.
  - Put the two bridges where they fit: in the brow of the visor, or over the nose bridge.
- **Puck compute: a bought Particle Tachyon board** (Qualcomm 6490-class SoC, 85 x 56 mm, about 18.5 mm tall,
  Wi-Fi 6E, Bluetooth, USB-C, DSI, CSI). It sits inside the puck on standoffs.
  - Our puck board carries the battery management, the fan control, the power button, the status LED, the
    microSD slot (if the Tachyon has none), the user USB-C port and the tether receptacle.
  - It connects to the Tachyon's connectors. Look up the real connector types and pinouts in Particle's
    datasheet.
- **Cameras and sensors in the glasses** (each a bare sensor module on its own small flex, sized to fit; no USB
  camera boards):
  - 2 outward cameras on the front of the visor, near the outer corners, for passthrough and tracking: OV9282
    global shutter, or a smaller equivalent;
  - 1 downward-facing camera under the visor, for hand tracking;
  - 2 infrared eye-tracking cameras, one per eye, at the lens rims, with 850 nm IR LEDs around each lens;
  - a 6-axis IMU (TDK ICM-42688-P or equivalent) on the visor board;
  - 2 MEMS microphones (PDM);
  - 2 small speakers in the arms, firing towards the ears (open-ear);
  - volume up/down buttons on the right arm.

  Get the camera data to the Tachyon. One option is a USB 3 hub in the glasses with CSI-to-USB bridges. Another is
  raw MIPI CSI over the tether into the Tachyon's camera inputs, combined where needed. Pick what fits, and record
  why in `decisions`.
- **The tether.** It is a custom detachable cable of about 1 m: a shielded micro-coax harness with a small latching
  board connector at each end, for example I-PEX CABLINE-CA II PLUS, receptacle 20790-060E-02. It plugs into the
  end of the left arm and the top of the puck.
  - It carries the two video links (4 DP/eDP lane pairs, 2 AUX pairs, 2 HPD), the camera data path you choose,
    USB 2, I2C, control lines, and power for the glasses (budget about 5 W; use a higher voltage over several
    pins and regulate in the glasses).
  - USB-C cannot carry two single-stream displays plus USB 3, so do not use it for the tether.
- **Puck power and ports.**
  - Battery: about 35 Wh, 2-cell Li-ion, with a charger that accepts USB-C PD.
  - Ports: one USB-C on the bottom edge for charging and data. There is no video input.
  - Power button, status LED, microSD slot (up to 1 TB).
  - Runtime target: about 3 hours.
- **Cooling.** The glasses are passively cooled. The puck has a small blower fan with vents on its top face, which
  faces up when clipped on.

**Size.**
- **Glasses:** about 160 mm across the front, about 50 mm tall at the lenses, arms about 140 mm long. One size,
  Standard.
  - Weigh them, and aim for as light as the parts allow: about 150 g. Report the weight.
  - The arms fold like ordinary glasses.
- **Puck:** about 150 x 72 x 22 mm, about 300 g, with a spring clip on the back for a pocket or belt.

**Look (match the photos, without the brand):**
- **Visor:** one smoothly curved, wrap-around front in glossy dark smoked tint, with a thin matte black or
  gunmetal frame band around its top and sides. The outward cameras sit behind small windows in the front, near
  the outer corners.
- **Inside:** a dark knit-fabric-textured face surround, two round lens rims, and soft nose pads.
- **Arms:** slim, matte dark grey, with a small bend behind the ear. The tether leaves the end of the left arm.
- **Puck:** a rounded dark-grey slab, a speaker/vent mesh at one end, a raised clip on the back, the power button
  and USB-C on the edges.

**Construction (decided):**
- **Glasses frame and arms:** PA12 nylon printed by MJF at JLCPCB's 3D printing service, dyed black. The front
  visor window is a separate tinted clear part (SLA clear resin, tinted, or cast acrylic).
  - Optional magnetic light blockers clip to the face surround.
  - Interchangeable nose pads.
- **Puck shell:** PA12 MJF or CNC aluminium, whichever fits the fan and battery better.
- **Boards:** JLCPCB fab and assembly.
  - The visor board is rigid-flex or a rigid board with flex tails: bridges, IMU, mic, camera and LED connectors.
  - Small arm boards or flexes carry the speakers, buttons and the tether receptacle.
  - The puck board carries power, charging, fan, ports, the tether receptacle and the Tachyon interconnect.
  - Show every cable and flex in the build video.
- **Bought and hand-fitted:** the two SeeYA panel-and-lens modules, the Particle Tachyon, the cameras (if they
  are modules), the speakers, the fan, the battery pack and the tether harness.

Record these as bring-up risks in `decisions`:
- Particle does not document DSI and DisplayPort running at the same time on the Tachyon (Qualcomm's QCS6490 doc
  says the chip can). Confirm with Particle. If it cannot, the fallback is a side-by-side single stream through a
  DP-to-dual-DSI bridge.
- The Lontium bridges need vendor firmware and a Lontium FAE. LCSC stock must be checked live.
- The SeeYA panels need a panel driver and device tree for the Tachyon, which so far supports only ILI9881D DSI
  panels.
- The 1 m CA II PLUS harness is a custom order from I-PEX; their standard lengths stop at 300 mm. Signal quality
  at 1 m must be checked.
- A thin, light frame and passive cooling of the glasses-side bridges (about 1-2 W each) must be confirmed on the
  built unit.
