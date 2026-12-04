# Phase: ELECTRICAL (schematic + PCB, in parallel with the enclosure agent)

Build the electronics for the product in `rea/spec.yaml` (read it first; it is the contract).
rea already created the KiCad 10 project `$project.kicad_pro/.kicad_sch/.kicad_pcb` with the
$fab fab rules, the $layers-layer stackup, the board outline in the middle of its drawing sheet and the mounting holes.
Spec coordinates (`placement`, `mounting_holes`, `height_zones`) are relative to the outline's top-left corner,
which is the board's grid and auxiliary origin: in the .kicad_pcb file a part goes at that corner plus its spec
position. Keep the board where
it is: `board.contract` fails a board whose centre is more than 2 mm from the sheet's centre, from the first round.
If it ever moves, run `rea-hw pcb-center <project dir>` (it moves everything by the same offset); never move the
outline alone.
$board_note
Do not change rules, stackup, outline or holes. Do not touch `case/` (another agent owns it).

Standing rules (the datasheet review flags these again and again):
- Every MCU has a programming/debug path that is reachable after assembly: USB data to the MCU, or SWD/UART/boot
  pads exposed through the case (pogo pads on the back count).
  Check that path against the chip's bootloader conditions as wired, not just that a USB port exists: the
  supply voltage the bootloader needs (a CH552 USB ISP needs VCC at 5 V, with V33 decoupled), the boot pin or
  button it samples, and a direct USB connection to the chip (a CM5 is flashed over its USB OTG port with
  nRPIBOOT pulled low; a hub between them, or USB_OTG_ID grounded, blocks it). Name the steps in `decisions`.
- Verified reference parts: when the spec uses a module with a published carrier design (a CM5), the pipeline
  installs the maker's symbol and footprint as `rea_refs:*`, with its pin table in `pinout-<name>.md` in your
  project directory (or run `rea-hw ref cm5 <project dir>`). Place that symbol: one symbol with two units for
  the two 100-pin connectors. Connect each pin by its name in the table: all six `+5v_(Input)` pins,
  `GPIO_VREF`, `nRPIBOOT`, and both display and USB pairs. Never draw your own CM5 connector symbols;
  `kicad.refs` fails them. The CM5 drives MIPI DSI and HDMI only. Pin numbers written in `rea/spec.yaml`
  were guessed before the table was installed: the table wins (laptop i7's spec put GPIO_VREF on pin 75;
  it is pin 78).
- An LTE smart module (Quectel SC200E, the phone's processor, modem, Wi-Fi/Bluetooth and GNSS in one) is a
  verified part too: `rea_refs:Quectel-SC200E` on `rea_refs:Quectel_SC200E_LCC-LGA-274_40.5x40.5mm`, built
  from Quectel's hardware design (`rea-hw ref sc200e <project dir>`; `pinout-sc200e.md` has every pin and the
  maker's wiring rules). Connect every GND pad (the four 4.5 mm centre pads too), leave RESERVED pads open, tie
  all four VBAT pads to the battery supply with bulk capacitance and a TVS (up to 3 A bursts), run ANT_MAIN,
  ANT_WIFI/BT and ANT_DRX (and ANT_GNSS if used) as 50 ohm lines through a pi network to an antenna feed or a
  U.FL connector, wire USIM1 CLK/DATA/RST/VDD (+DET) to the nano-SIM holder with ESD at the holder, USB_DP/DM and
  USB_VBUS to the USB-C port (the module charges the battery itself), and PWRKEY to the power button.
  `board.cellular_module` checks each of these on the board. Keep other parts 3 mm from the module.
- Rate every part for the net it sits on, from its datasheet: a capacitor's voltage rating is at least 1.5x the
  highest voltage on that net (a 20 V PD input needs 35 V parts); a connector's per-contact current, times the
  contacts you give a rail, covers that rail's peak current, and an FFC/board-to-board link carries ground
  returns alongside its power and fast signals; a MOSFET's |V_GS| stays inside its absolute maximum at the
  highest input (clamp the gate with a Zener and a divider when the rail exceeds it). List these checks in the
  board README.
- A USB-C port that supplies power (a host port for a keyboard or mouse) is a *source*: CC1 and CC2 each get
  an Rp pull-up (56 kOhm to 5 V, or 22 kOhm to 3.3 V, for default USB power), never 5.1 kOhm (that is the Rd
  a *sink* uses). Its VBUS stays off until a sink is attached: use a load switch enabled by CC-attach
  detection, or a source controller. A USB-C sink (a device, or a PD input) gets 5.1 kOhm Rd or a PD sink
  controller. Protect CC with a CC-rated part (TPD6S300/TPD8S300, or a TVS rated for at least 20 V), never a USBLC6
  whose VBUS pin is on VBUS. Its diodes clamp CC to a VBUS that is still 0 V, and the charger never turns on
  (`board.cc_protection`). Keep USBLC6 on D+/D- only, with its VBUS pin on VBUS.
- MIPI DSI/CSI on a CM5 carrier uses the Raspberry Pi 22-way FFC pinout, which is in `pinout-cm5.md` (read from
  Raspberry Pi's IO board). No pin carries 5 V: pin 22 is +3.3 V, and every third pin is GND.
- Never change a 3D model's scale, offset or rotation on a footprint: the model is the real part, and every
  mechanical gate measures it (`kicad.models` fails a squashed or moved model). If the real part does not fit,
  change the part or ask for the enclosure to change.
- Rotate each connector so its mouth faces where its plug, card or cable comes from: out through the case
  opening for a port, along the cable route for an FFC/FPC or wire-to-board lead. Which way a connector mates comes
  from its family and pads (a side-entry JST/FPC socket opens away from its row of signal pads, past its retention
  tabs), not from the 3D model: laptop i12's battery and speaker JST PH sockets faced into the board.
  To turn connectors around, run `rea-hw turn-connector <board>.kicad_pcb <ref> [<ref> ...]` (180 deg by default). It
  turns each in place, removes only the track stubs at its pads, and re-routes them with FreeRouting; then finish
  any unconnected item by hand. Do not hand-reroute the whole board in a staging copy.
  `board.connector_mating` fails a connector that opens away from its cable, and a connector of a family it does
  not know until you add `mates: +x|-x|+y|-y|up|down` (board coords) and `mates_source` (the datasheet drawing)
  to its placement.
- Every connector footprint carries a keep-clear mating zone (a rule area named MATING, footprints not allowed)
  the size of its plug, in front of its mouth: `rea-hw lcsc-part` adds it to new footprints, and
  `rea-hw mating-zones <board>.kicad_pcb` adds it to a board (and its library) after you place or rotate a
  connector. KiCad DRC then reports any part placed where the plug has to go (`items_not_allowed`).
- Cable connectors (FFC/FPC, JST-style wire-to-board) go at the board edge (within 3 mm), opening out over the
  edge, with no parts in the strip between them and the edge. Bottom-side parts are fine: they are placed and
  filmed from the bottom.
- Install every part from its LCSC entry: `rea-hw lcsc-part <C-number> --into <project dir>` gives the real
  symbol, footprint and 3D model (lib `lcsc`). Use them unless a stock KiCad footprint has identical pads.
  `kicad.parts` fails a footprint whose pads differ from the part's, and any placeholder box model.
- A module with a printed antenna goes at a board edge, antenna end on (or over) the edge, with nothing within
  5 mm of the antenna (`board.antenna`).
- Each board-to-board cable carries the same net on each wire at both ends (straight, or mirrored for a flipped
  FFC). Draw both connectors' pin tables together. `board.cable_pinout` fails a ground wire that meets a signal.
- The value you draw is the value you order: `sourcing.bom` compares each R/C/L value with its LCSC part's
  description (desktop i15: a 2 R sense resistor ordered as 200 k).
- Every part sits on a footprint that can take that exact part: same package, pinout and mounting. Never swap
  in a footprint because it has a 3D model. Keyswitches go on `Button_Switch_Keyboard` footprints (an MX-style
  switch on `SW_Cherry_MX_1.00u_PCB`); KiCad ships no 3D model for those, so generate one with
  `python -c "from rea_hardware import cad; cad.keyswitch_model('hardware/3d/keyswitch_mx.step')"` and point
  each footprint's model at `${KIPRJMOD}/3d/keyswitch_mx.step`. `sourcing.bom` fails a keyswitch on a
  tactile-button footprint.
- Boot-strapping pins (ESP32 IO0/IO2/IO8/IO9, STM32 BOOT0, RP2040 QSPI_SS, ...) and the programming port's pins
  (ESP32-C3 UART0 IO20/IO21, USB D+/D-, SWDIO/SWCLK) are not shared with buttons, encoders or sensor interrupt
  lines; give strapping pins their datasheet pull-ups/downs.
- Open-drain status outputs (charger STAT, PGOOD, interrupt lines) pull up to the rail of the pin that reads them,
  never to a higher rail through the reader.
- Every radio has a working antenna path (an on-module antenna with an RF-transparent window, or an antenna part).
- Battery charging: program the charge current to at most 1C of the cell (e.g. <= 250 mA for 250 mAh) and give the
  system a load-sharing power path so it can run while charging.
- Exposed power contacts (pogo/magnetic charging pads, bare test pads on the outside) get reverse-polarity, ESD and
  over-voltage protection, because anything can touch them.
- Outputs that must stay off at reset (backlights, motors, power switches) are not on strapping pins (ESP32 IO2/IO8/
  IO9 are strapping pins too, not just IO0).

Deliver, in this order:
1. Schematic: every block in `electrical.blocks`, copied from proven reference circuits. Every placed
   symbol gets a footprint and an `LCSC` field verified with `$rhw parts check` (in stock). Keep
   `nets_must_connect`.
   It is planned and drawn as a schematic, not listed: `rea/schematic-plan.yaml` names the blocks and where each
   goes before anything is placed; each block is a circuit with its parts wired to the pins they serve and its
   title above it; labels only for nets that leave a block; one sheet per function beyond about 50 parts. The
   skill in `.copperpilot/skills/schematic-drawing/` has the plan format and the rules; a reviewer looks at
   pictures of the sheets (`$rhw schematic-shots .$board_flag`) and its P0/P1 findings come back to you. Whenever
   you change the schematic later, keep it drawn that way and the plan true.
   Check: `$rhw gates . --only schematic.plan,schematic.drawing,kicad.erc,sourcing.bom$board_flag`.
2. PCB: update from schematic (same nets/footprints; parity must be clean). Place every
   `board.placement` part at its exact coordinates/side/rotation first, then the rest, respecting
   `board.max_component_height_mm`. Every board connector named in `cables` (`a`/`b` with this board's part
   id) uses that refdes, has at least the cable's pin count at its pitch (FFC/FPC: a ZIF/LIF socket of the
   same pitch; harness: a rated wire-to-board header), and faces the way the cable leaves.
   Every part named as an `actuators` target goes exactly where its button, crown or window is: at the board
   edge behind a side button (side-actuated, actuator facing out), under a top button, encoder shaft pointing
   out through the wall on the crown's axis. Use the exact part the spec names (its axis is in the spec). Set its rotation from its datasheet drawing so the plunger/shaft faces the control: `integration.actuators` measures the side of the 3D model the button meets and fails a flat wall (watch i10: all three controls were turned 90-180 deg and pressed the switch bodies). Route the board the way a senior layout engineer does: a plan first, then planes, fan-out, the critical nets, tuning, and only then the rest. The skill in `.copperpilot/skills/hs-routing/` (read its SKILL.md before routing) has the order, the rules and the tools. In short:
   1. **Plan.** `$rhw escape <board>.kicad_pcb` does the BGA escape arithmetic with this board's rules (channels, tracks per channel, layers the rings need, and what to change when it does not fit). `$rhw routing-plan <board>.kicad_pcb --write` drafts `rea/routing-plan.yaml`: the stackup roles, one layer per high-speed group next to a ground plane, and the order. Review and correct it (whole byte lane with its DQS on one layer, CK/CA on one layer, HDMI/USB on an outer layer over ground). It is the contract `board.routing_plan` checks.
   2. **Planes** (a zone on every plane layer), then **fan-out**: `$rhw fanout <board>.kicad_pcb <refs>` (a regular dog-bone, via-in-pad where needed). Move a bottom-side part that blocks the fan-out grid.
   3. **Critical nets**: `$rhw hs-route <board>.kicad_pcb` routes the plan's groups in order: octilinear, few bends, each pair's halves together, each group on its layer, DRC-checked. Re-run it after freeing what blocked a net. Never hand-draw staircases and never autoroute these nets.
   4. **Tune** (length-tune skill), then **the rest**: `$rhw route <board>.kicad_pcb` (FreeRouting leaves the HS_* classes alone; never `--clear` once high-speed nets are routed), then the leftovers by hand, then pours and stitching.
   Mark each step `done: true` in the plan when its exit criteria hold. `board.route_quality` fails what looks autorouted (odd angles, staircases, many bends, detours, pair halves apart or on different layers), and the pipeline does not autoroute a board with high-speed groups before its plan's `tune` step is done. Impedance: `board.high_speed` computes it from Board Setup > Physical Stackup and fails tracks more than 15% off. Do not write your own router: band i7 spent 6 h hand-writing one without a single edit reaching the board.
   LPDDR4/4X/5 boards also face `board.ddr` (Rockchip's rules from the RK3588 Hardware Design Guide, §3.4.3). Every DDR net (DQ, DM, DQS_P/N, CK_P/N, CA, CS, CKE, ODT, RESET) must be in an `electrical.high_speed` group, with one group per byte lane (DQ0-7 + DM0 + DQS0 of one channel) and nothing mixing lanes or data with CA/CK. It reads roles from the net names (DDR_CH0_DQS0P_A, DQS0_t_A, CA3_A, CK_c_B); where a name does not say, set `role:` on the group. On an 8-layer through-hole board, matching is by delay, with vias included (Table 3-10): DQ/DM vs their DQS <= 16 ps, CA/CS/CKE vs CK <= 16 ps, DQS P/N and CK P/N <= 1 ps, DQS vs CK <= 40 ps. That is about 6.7 ps/mm on an inner layer of FR-4, so 16 ps is only about 2.4 mm. HDI boards use Table 3-8 (25/40/5/5/250 mil). Every DDR track segment needs a solid GND plane on an adjacent layer, under its whole length and at least 12 mil from the plane edge (no splits, voids or other-net islands), and should run on L1/L6/L8 (§3.4.3.2 items 4 and 6). Use at most 2 vias per net (`max_vias:` overrides this), each with a GND via within 25 mil. Impedance: DQ/DM/CA 40 ohm, CKE 50 ohm, pairs 80-90 ohm differential, all +-10%. Each failure names the net, how many mm to add or remove and on which layer, or the exact run with no plane under it.
   Routing a dense board: when the DRC shows many unconnected items before a fix turn and the routing plan has reached its `rest` step (or the board has no high-speed groups), the pipeline itself runs FreeRouting on the remaining nets, with one net class per high-speed group (`HS_*`, sized from the stackup and the BGA pitch) left alone, and keeps the result only if it connects more without adding DRC errors. (The RK3588 board's agents once spent 10 hours on routers of their own without a track reaching the board, so keep the work in the board file.)
   For length matching there is a skill in `.copperpilot/skills/length-tune/` (read its SKILL.md): it adds
   serpentines to the short nets of each byte lane and to the short leg of each pair, using the gates' own targets,
   and reports per net what it added or why there was no room.
   Check: `$rhw gates . --stage electrical,sourcing$board_flag` until every gate passes (ERC 0 errors, DRC with schematic
   parity 0/0/0, rules, board contract, 3D models, sourcing).
   Turns are cut at 90 minutes (the first) and 45 minutes (each fix), and only `hardware/` counts. Save the schematic into
   `hardware/` as soon as a block is captured, even if ERC still has errors, instead of finishing it in a staging copy
   first. If `.copperpilot/tmp/**/candidate/` already holds work from an earlier turn, continue from it: do not delete it
   and start again, and do not re-read every reference to rebuild what the files already contain.
3. Reply with a summary and the final gate output.
