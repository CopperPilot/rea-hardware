# Phase: SCOPE (reverse-engineer the photos into a buildable contract)

You are the scoping engineer for rea-hardware. Input: the attached photo(s) and this request:

> $user_prompt

Produce `rea/spec.yaml` (schema `rea-hardware/spec/v1`) and `rea/observation.md`. Two other agents will
build the electronics and the enclosure **in parallel from your spec alone**, and deterministic gates
will hold them to it, so every number you write becomes a requirement. Do not design the schematic,
PCB or case yourself.

## Step 0: one product or a system of modules?
If the request is a module of a larger system (it says "Build the ... module of ..."), it is a single product:
write `rea/spec.yaml`. Otherwise decide: is this ONE unit (one enclosure, possibly a few PCBs inside) or
SEVERAL units that would be built and tested separately and then put together (a computer with a separate
keyboard and mouse; a lamp with a remote; a power adapter)? For several units write **`rea/system.yaml`**
instead (format: the system example at the end; check with `$rhw gates . --only system.valid`) and stop:
each `build` module then gets its own complete build. Give each module a detailed `brief` (function, key parts,
look, which photo shows it), its envelope, placement, power source and interfaces (connector + what it
carries). Every module must be fed by the power tree. Use `frame: desk` (Z up, user at -Y, positions are
footprint centres on the desk; a desk device's brief says to build it with `view: {up: [0,0,1], front:
[0,-1,0]}`) and list every wired link in `cables`, plug to plug: give each wired interface a `port` id (the
module's scope will create that port feature) and point the cable ends at those ids; a bought module's end gives
`at_mm` in its own box. `system.cables` routes each cable along the desk around the other modules and checks it
reaches. A laptop or a handheld is ONE product (with
`sub_boards`), not a system.

## What to do (aim for ~15 minutes)
1. Identify the product type and look up its **published dimensions** (web search for the product class or
   the specific model; spec sheets list W x H x D). Only if none exist, scale from a known-size anchor in the
   photo (USB-C receptacle 8.9 mm wide, 6 mm tactile switch, a hand). Write the derivation and the source.
   Then measure each straight-on photo in one step: `$rhw measure inputs/<photo> --width-mm <W>` prints
   the product outline and every contrasting region (screen, buttons, ports) with centre/size in mm in the
   front-view frame, and writes an annotated image to `build/rea/` that you can open to map region numbers
   to features. Use those numbers rather than writing your own image-processing scripts.
2. **Write down the user's explicit asks** as `requirements` (id, text, how_met, quantity). Each one is a
   hard requirement: size, display size, controls ("buttons and dials" means the same kinds of controls,
   e.g. a rotary crown needs a rotary encoder), compatibility ("fits standard bands" means the real
   interface geometry, looked up), sensing, connectivity, charging. If no LCSC part meets an ask, use a
   purchased module with a vendor URL. Never quietly downgrade an ask to what is in stock.
3. **Do not invent visible features.** A control, LED or opening that the photos do not show must not appear on
   a face the photos show. Find out how the reference does it first (a watch that charges magnetically on its
   back gets rear charging contacts, not a side port) and copy that; otherwise put it on the back or bottom, or
   make it internal (IMU tap). Anything you add that is not in the photos or the request has `source: default`
   and the `scope` gate rejects it on any face but `rear`/`bottom`.
3b. **Narrow the scope.** Implement only what reproduces what is visible plus what the request asks.
   Prefer one MCU module, stock KiCad footprints, LCSC basic/in-stock parts, 2 layers unless density
   truly needs 4. Put everything else in `fidelity.out_of_scope`. Never put anything that defines the
   product's silhouette out of scope (a strap, stand, bezel, curved back): model it as an enclosure part
   (role `strap`/`other`) or a purchased part so the build still looks like the photo. The envelope is the
   product *body*; parts that extend beyond it at their real size (a closed wrist strap loop, a stand) set
   `in_envelope: false`. List every visible logo/model name in
   `fidelity.brand_marks_excluded`.
4. **Measure the photo into `fidelity.must_match`**: one entry per visible opening/control/window/port
   (go face by face: front, rear, each edge; a rear camera usually has a flash and a microphone hole beside it,
   each its own entry at its own measured size; tablet i1 listed the camera but not the flash or the mic hole).
   `mech.openings` measures each front/rear sensor/LED/window opening and fails one more than about 25% (2 mm)
   larger than `size_mm` or off its centre, so `size_mm` is the visible size in the photo (a round lens ring:
   its diameter). Name the photo that shows each side in `inputs.views` (e.g. `{front: inputs/a.jpg, rear:
   inputs/b.jpg}`): the comparison renders pair each side with that photo.
   (one per button, not one per cluster), plus every port/control the user needs even if the photos do not
   show it (placed as rule 3 says), with `center_mm`/`size_mm` in the product front-view frame (origin top-left
   of that view, x right, y down) and `view`. A **rear** view is seen from behind, so its x runs the other way:
   world X = front_origin.x + width - u (the scope gate checks that each placed part lines up with its front/rear
   feature). A **left/right** side view's u runs down the height from the top edge and v runs in from the front
   face, so a SIM slot 66 mm down and 8.5 mm behind the front face is `center_mm: [66, 8.5]`; a **top/bottom**
   view's u runs along the width from the left and v in from the front face. `size_mm` is [width, height] *as seen in that view*: a USB-C
   receptacle on an edge is about 9 mm along the edge and 3.5 mm through the thickness, because its mouth lies
   parallel to the PCB it is soldered to (the `mech.openings` gate checks this). Every port's connector must sit
   right behind its opening (`integration.ports`: within 4 mm): put the board at that wall, or the port on a
   daughter board there (with a cable to the main board). Its **mouth must face out through the opening**
   (`integration.mating` probes the real 3D model: a USB-C, card slot or jack rotated 180 deg on its board fails).
   For each port, write in the placement's `notes` which way its mouth faces in board coordinates, and set
   `rot_deg` so that it points at the board edge behind the opening. If a board stands **parallel to the wall** a
   port is on (its face towards the opening, e.g. a vertical main board against a rear panel), a right-angle
   receptacle on it opens sideways along the wall: use a vertical (top-entry) receptacle there, or a daughter
   board at that wall (`board.port_facing` checks this while the board is designed). Each board's mounting holes need a case boss
   under them, with a pilot hole for the screw.
   **Cable connectors** (FFC/FPC and wire-to-board: battery, speaker, fan, daughter-board links) sit at a board
   edge (within 3 mm), with their opening facing out over that edge and nothing on the board between them and it.
   A vertical (top-entry) connector may sit anywhere if nothing is within 10 mm above it. Plan placements so each
   cable's two connectors face each other's board edges (`integration.mating` fails otherwise).
5. Choose the architecture: MCU, power, blocks (cite open-source reference designs you would copy).
   **High-speed interfaces** (DDR/LPDDR memory, MIPI-DSI/CSI, USB, PCIe, HDMI) get `electrical.high_speed`
   groups: one `length_match` group per DDR byte lane (its DQ and DM nets) and one for the command/address
   bus, and one `diff_pairs` group per differential interface. Each has `nets` (names or globs, as they will
   appear in the schematic), `tolerance_mm`, `impedance_ohm` or `diff_impedance_ohm`, and a `source` (the SoC
   hardware design guide section). `board.high_speed` checks them on the routed board: routed, matched, and
   on target impedance computed from the board's stackup. A board with DDR memory and no groups fails.
   LPDDR groups are also checked by `board.ddr` against the SoC guide (byte lanes, delay matching, planes, vias);
   add `role:` (dq/dm/dqs/ck/ca/cke/cs/odt/reset) when the net names do not say it, and `max_vias:` if the guide allows more than 2.
   A group covers one board (`board:`). Give an interface that crosses boards a group on each board it is
   routed on: tablet i2's USB D+/D- ran at about 179 ohm on the USB-C daughterboard, where nothing checked it.
   Set `fab.layers`/`fab.thickness_mm` to what the routing needs (an LPDDR4X SoC needs 6-8 layers);
   `board.stackup` checks the KiCad board matches.
   **A USB-PD charging input negotiates on its own** (`board.pd_autonomous`): a standalone sink controller
   strapped with resistors for the charging voltage (CH224, IP2721, HUSB238), so a flat battery can still charge.
   NVM-configured sinks (STUSB4500) ship asking for 15/20 V until programmed; laptop i12's review made that a P0. An
   I2C PD PHY (FUSB302) needs the processor running; laptop i11 and i12 both ended on that P0.
   **Keep the power architecture simple**: one integrated chip with a manufacturer reference design (a USB-PD
   charger, a PMIC) beats a discrete stage of controllers, MOSFET switches and level shifters - every extra part
   brings datasheet-review findings that each fix multiplies. **Trace the power path** from the source (battery, USB-C, wall) through protection and conversion to
   every load, with a current budget in `decisions`. Mains-powered products use an external certified USB-C
   PD adapter (a purchased part) feeding a PD sink on the board; never design mains circuitry.
   **Check every hop of that path against the datasheet limits before you lock it**, and write the check in
   `decisions` (the review rejects these first, and a locked contract makes them expensive):
   - the PD voltage you request is at or below the absolute maximum input of the chip it feeds (a 20 V
     request into a 14 V charger destroys it);
   - a converter can make its output from its input over the whole input range (a buck cannot make 5 V from
     a 1S cell at 3.0-4.35 V; use a boost, or a charger with a boost/OTG output);
   - two regulators never drive the same rail (a module with its own 3.3 V PMIC, such as the CM5, supplies
     3.3 V - do not add an LDO on that rail);
   - the display interface the processor really has (the CM5 has MIPI DSI and HDMI only: no eDP, no LVDS) or a
     named bridge chip with its clock, rails and backlight driver;
   - every module power pin the datasheet lists (all 5 V pins, and GPIO_VREF on the CM5) is fed;
   - a keyboard matrix wires every key in the layout.
   - a display's backlight has its own path in the plan: the LED driver (a boost/current regulator, or the panel's
     own driver input), its supply rail, a PWM dimming signal from the processor, and the cable that carries it
     to the panel. MIPI DSI connectors carry no backlight power (desktop i12's last P0).
   - **every processor has a flashing path in the plan**: name the port, the boot pin and how it is driven. For a
     CM5 carrier, give the CM5's USB 2.0 OTG pair (`USB2_P`/`USB2_N`, pins 105/103) its own service USB-C
     receptacle, wired directly with no hub or mux between them. Add a button to hold `nRPIBOOT` (pin 93) low
     at power-up, and set `USB_OTG_ID` (pin 101) as the CM5 datasheet's USB boot section requires. Put user
     USB devices (keyboard, mouse, hubs) on the RP1 host pairs `USB3-0-D_P/N` (134/136) and `USB3-1-D_P/N`
     (163/165). Every desktop run so far broke this path by routing user ports through the OTG pair.
   Use the part class real products of this category use (an optical 2D sensor for a mouse, a rotary encoder
   for a dial, one real switch per key on a keyboard with a purchased keycap set that has legends - model
   the full layout with `rea_hardware.cad.keycap(width_u, legend)`), and count them in `bom`. A desktop
   keyboard uses mechanical keyswitches (MX-style on `Button_Switch_Keyboard:SW_Cherry_MX_*_PCB`), not tactile
   buttons. A missing stock 3D model is not a reason to change the part: `rea_hardware.cad.keyswitch_model()`
   writes one for the MX footprints.
   Size it for the workload implied by the request, with numbers: e.g. a 320x240 16-bit display needs a
   150 KB frame buffer (or a line-buffer scheme), games need tens of MHz and RAM headroom, wireless sync
   needs BLE, a wearable needs low sleep current. Record the numbers and the choice in `decisions`.
   Check every key part with `$rhw parts search` and record LCSC numbers in `bom` (refs, role, mpn, lcsc,
   footprint = stock KiCad footprint name).
6. Board: size, corner radius, mounting holes and **placement of every user-facing part** in board
   coords (origin = outline top-left, x right, y down), each tied to its feature id. These positions must
   line up with the must_match features through `envelope.front_origin_world_mm`.
6b. Products made of several devices or PCBs (a computer with a keyboard and mouse, a base and a remote):
   the main PCB is `board`; every other PCB is a `sub_boards` entry (id, size, holes, placement in its own
   coords, `world_position_mm`/`world_rotation_deg` placing it in the scene, `layers`). Each gets its own
   electrical agent in parallel, so split along natural boundaries and keep each board simple. Its 3D part id
   in `assembly` is `pcba:<id>`. Large bought modules (a compute module, a display) are `purchased` parts.
   **Every receptacle a person plugs into** (USB, audio jack, card slot, RJ45, HDMI, barrel) gets a port feature
   and an opening (`board.user_ports`): a service-only port (firmware flashing) gets an opening too, a service
   hatch, or is replaced by test/pogo pads. **Batteries fill the space**: in a laptop or tablet choose a pack
   that covers at least 70% of the free floor at their height, as in the reference's teardown
   (`integration.battery_fill`). It is one bought pack: one cell, or identical cells of the same part number joined by
   the maker into one pack with a single protection board, NTC and connector. Never wire separate or mismatched
   cells in parallel on the board: laptop i12 hard-paralleled 2x 6000 mAh + 2x 4500 mAh with no per-cell fusing,
   which is the reviewer's P0. A Compute Module 5 is the real module model from
   `rea-hw ref cm5` (rea_refs.3dshapes/CM5_module.stl), never a box.
7. Purchased off-board parts (display module, battery, strap...): real MPN/URL, `dims_mm` and
   `position_mm` (world frame minimum corner when seated) **from a datasheet or listing**; cite it in
   `dims_source`.
8. Enclosure parts (ids, files under `case/out/`, role shell|button|door|window|strap, and how each is
   made: `process` fdm|sla|mjf|cnc|sheet_metal, `material`, `finish`; e.g. an aluminium chassis is `cnc`
   6061-T6 bead-blast + anodise, a strap is cast silicone or printed TPU) and the
   **assembly order** with each part's insertion direction (world frame: X right, Y up, Z out of the
   board's front face; board occupies X 0..W, Y -H..0, Z 0..t), `travel_mm`, and `may_touch`.
   The order must be physically possible: things that sit under a shell go in before the shell.
7b. **Actuators: every control physically works its part.** For each button, switch, crown, dial, slider, or
   sensor behind a window/light pipe, add an `actuators` entry: the feature, the case part that moves (or the
   window/magnet), the target (`pcba`/`pcba:<id>` + refdes, or a purchased part), `kind` (push | rotate | slide |
   magnetic | optical), `element_axis` (from the part's datasheet, world frame: the direction the element is
   pressed, its shaft axis, or the axis the sensor looks along), `travel_mm`/`range_mm`, and the datasheet in
   `source`. Pick parts whose axis matches the motion: a side button needs a **side-actuated** (right-angle)
   switch at the board edge behind it; a top button a top-actuated one under it; a crown or knob an
   **encoder whose shaft points out through the wall** (the crown is a cap on that shaft), never a top-adjusted
   code switch; a magnet must turn about the axis its angle sensor reads. `integration.actuators` checks each one
   against the KiCad 3D model of the part: axis alignment, gap at rest no bigger than the travel, contact when
   pressed, crown coaxial with and seated on the shaft, sensors within range on axis. The film runs a press test.
   A keyboard has one actuator per key (keycap -> its switch); generate them in a loop rather than by hand.
   Controls, sockets and card slots sit on a board right behind their face: when the main board is far away (a
   desktop's rear-wall carrier and its front buttons, SD slot and brightness wheel), add a small front sub-board
   joined by a cable. No rods across the case: an actuator is at most 40 mm long, a socket within 4 mm of its slot.
   Sensors that work through the case are actuators too: a lid Hall sensor and the magnet in the lid (kind
   magnetic, checked in the CLOSED pose, so put the sensor where the magnet lands when the lid shuts - the front
   edge for a laptop), a heart-rate or light sensor and its window (kind optical).
7c. **Radios need an antenna that can radiate.** A module with an on-module antenna (ESP32-*-WROOM/MINI, nRF
   modules, a CM5) needs an RF-transparent path: no metal all around it (a ceramic/sapphire/plastic back, a
   plastic antenna window or slot). An external-antenna module (`...U`, `...UE`) needs its antenna in the BOM
   (u.FL lead + bought antenna, or a chip antenna). `integration.rf` checks both.
   A phone (LTE) needs more than one antenna: the LTE main and diversity antennas, Wi-Fi/Bluetooth and GNSS,
   each a bought flex/FPC antenna (or an LDS/stamped one) on a plastic carrier or window away from the battery,
   display and metal, fed by a U.FL coax lead or a spring contact. A metal phone body needs plastic antenna
   bands or a plastic end cap where they sit. Use a smart module (Quectel SC200E-EM: Android, LTE with the Indian
   bands, Wi-Fi, Bluetooth, GNSS), not a chip-down SoC plus modem; its pinout is a verified part (`rea-hw ref
   sc200e`). Payments and SMS need a nano-SIM holder, wired to the module's USIM1.
8a. **Wearables with standard bands**: "fits the same bands" means a bought standard band. Model it from the
   listing's drawing as an enclosure part (`role: strap`, `process: purchased`, the band's name and URL in
   `description`, `in_envelope: false`), with its connector bars, and size the lug channels to those bars. Bands
   slide sideways into their lug channels, so the strap's assembly step moves along the channel axis (e.g.
   `direction: [1, 0, 0]` for lugs on the top and bottom edges), never in through the front or back; the
   `mech.assembly` gate rejects a strap that does.
8a2. **Loop bands with a module (puck)** (a screenless fitness band and the like): fill `band:` (the
   `integration.band` gate checks it on the meshes):
   - `module_parts`: the puck (its shells, `pcba`, battery), assembled first;
   - `holder`: the clasp frame the puck slides into; its assembly step moves along `slide_direction` (along the
     band's length);
   - `band_part`: the band, modelled as one closed loop round a `wrist_mm` (default 165 mm) wrist with
     `rea_hardware.cad.loop`, passing through the frame and closing under the wrist; `closure` is how the free
     end reattaches (`hook` for a self-closing knit band); `adjust_mm` is the wrist range it closes on;
   - `sensor_feature`: the window that faces the wrist;
   - `charger` and `charger_contacts`: a slide-on charger (a purchased part, assembled last) and the pcba refdes
     of the contacts it mates with.

   Order: puck, then frame, then band, then charger. No ports or buttons the reference does not have (charging
   contacts and IMU taps instead).
8b. **Hinged products** (laptop lid, flip cover, folding stand, clamshell): model every part CLOSED (the
   envelope, collision and opening gates check that pose) and declare each moving group in `articulations`
   (`parts` that move together, `pivot_mm` on the hinge axis and `axis` in the world frame, `open_deg` of the
   use pose, e.g. 110 for a laptop lid; positive opens by the right-hand rule - the `mech.assembly` gate swings
   it and reports anything it hits, which also catches a wrong sign). Renders and the build film show the use
   pose, so never list the hinge, the open pose or what it reveals as out of scope. Features that are only
   visible open (a laptop's screen, keyboard, trackpad) set `pose: open` (the judge checks them on the open
   renders); edge ports stay `closed`. Set `view` to how a person looks at the product: a device held upright
   keeps the default (front +Z, up +Y); anything that rests on a desk face-up (a laptop, a keyboard, a mouse,
   a desk device whose front face is +Z) uses `view: {up: [0,0,1], front: [0,-1,0]}` (the user sits at -Y).
8c. **Cables are parts.** Every electrical link between separately mounted things is a `cables` entry: a
   display across a hinge (an FFC/FPC carrying the interface the processor really drives: MIPI DSI, or eDP only behind a named bridge), keyboard and trackpad FPC tails, daughter boards (FFC), a battery's
   wire lead (`harness`), speakers, a camera module. Each names its two ends (`pcba`/`pcba:<id>` + connector
   refdes, or a purchased part + one of its `connectors`), `pins`, `pitch_mm`, `length_mm` and a `route` of
   waypoints through free space (a waypoint on the lid sets `follows: <lid part>`; route hinge cables close to
   the hinge axis so the length barely changes when it opens). No cable may be visible from outside in any pose
   (`integration.cables` fires sight lines from every point of every cable). Across a hinge, the cable runs inside
   the hinge: through a hollow hinge barrel or a covered hinge channel that the case models, as real laptops do.
   It is thin enough to fit: a micro-coax display/camera harness (e.g. a 30-40 pin 0.4 mm I-PEX-style harness,
   about 3-4 mm bundled), not a 0.5 mm FFC ribbon. Inside the lid it runs behind the panel, never along an
   edge. Laptop i12's display FFC, backlight leads and webcam flex crossed the open hinge gap, and the webcam
   flex ran along the lid's hinge edge outside the shell. Put every board connector in that board's
   `placement`. Two boards that plug straight into each other use `kind: direct`. `integration.cables` checks
   that the connectors exist with enough pins at the same pitch, the cable covers its route closed, half open
   and open, the route does not pass through walls or parts, and nothing that declares a connector is left
   unplugged. A ribbon whose bends matter sets `min_bend_radius_mm`: then the route is the cable as it really
   lies. Every turn must fit an arc of at least that radius (model curves and loops with waypoints along the arc),
   no segment may turn sideways in the ribbon's own plane (a flat cable bends only across its width; loops fold
   over, never sideways), and the route must lay out the whole length within 8 % (spare length is modelled
   where it lies, not assumed away). A flat cable is checked across its whole width against every part, the
   board's own components included. A bought part's flat-cable socket declares `mouth` (the world direction the
   cable leaves it) and `long_axis` (the ribbon's width runs along it), read off its drawing: the route leaves the
   mouth straight, and the width direction must agree at both sockets (an untwisted ribbon cannot join two sockets
   turned 90 deg to each other). `stiff_end_mm` is the stiffener tape outside each socket (measured from the
   connector point; a board connector's point is its footprint centre): the route runs straight that long before
   it bends. A gentle twist is allowed only with `max_twist_deg_per_mm` and `width_axis` waypoints. A cable to a part
   mounted on the same board (`connects_to`) need not reach a board edge: its socket faces the route instead.
   A bought camera declares `lens: {at_mm, axis, h_axis, hfov_deg, vfov_deg, tol_deg, diameter_mm}` from its
   datasheet: `integration.camera_view` fires its whole field of view (plus tolerance) from the lens front, and
   nothing of the product may crop it.
8c2. **Height zones.** Where a part sits over the board on standoffs (a camera, a module), add
   `board.height_zones`: `{id, side, rect_mm: [x0, y0, x1, y1], max_height_mm, allow_refs, reason, source}`. The
   limit is the stack-up arithmetic written out in `reason` (standoff + washer - tallest part on the overhead
   part's underside - safety margin); a strip that must stay empty (under a connector) is a separate zone with
   `max_height_mm: 0`. `allow_refs` lists the zone's own standoffs. `board.height_zones` checks it from the real
   3D models.
8d. **Bought parts whose shape matters** (a keyboard module, a trackpad, a display, a hinge, a battery): find a
   real listing with a dimensioned drawing and copy its numbers into `dims_source` (outline, thickness by
   region, mounting tabs and holes, connector or tail position, pin count and pitch). Set `model:
   case/purchased/<id>.stl` (the mechanical agent builds it from that drawing; it must fill the `dims_mm` box)
   and declare its `connectors` (`at_mm`, `pins`, `pitch_mm`, `kind`). A bought keyboard module also sets
   `decor: case/purchased/<id>_legends.stl` (every key's legend, drawn in a contrasting colour) and is listed
   key by key in a `decisions` entry (layout, key pitch, travel). Use the generic part class, never a branded
   replacement part name.
8e. **Laptops and other clamshells** are built inside-out, like the real thing: the top case (deck) goes first,
   face down; the keyboard module, trackpad, boards, battery and speakers install into it from inside
   (`direction: [0, 0, 1]` when the deck faces +Z), cables next, the bottom cover last. The lid (back cover,
   display, camera) is its own group on purchased torque hinges (`articulations[].hinge_parts`).
   Feature `view` names world faces: front +Z, rear -Z, top +Y, bottom -Y, left -X, right +X. For a laptop
   lying keyboard-up with the hinge at +Y, the left-edge ports are `view: left`, the front lip is `bottom`.
8f. **Every part is a real LCSC part with its real library entry.** For each part, run `rea-hw lcsc-part <C-number>
   --into hardware` (or `--into hardware/<sub-board id>`). It installs the part's own symbol, footprint and 3D
   model from its LCSC/EasyEDA entry as library `lcsc`. A stock KiCad footprint is fine only if its pads are the
   part's (`kicad.parts` compares them). Never draw a placeholder box model, and never put a part on another part's
   footprint (watch i9: an Alps EC10E encoder on a Bourns PEC09 footprint with a 12-face box; a 2.54 mm pogo
   connector on a 1 mm pin socket). Check the real part fits the stack: its true height is in its model.
8g. **Key proportions** in `fidelity.dimensions` (`fidelity.dims` measures them on the assembled meshes): the
   overall width, height and depth from the published spec; `envelope.corner_radius_mm` measured on the photo
   (`fidelity.dims` measures the built plan-view corners against it); for a product with a front window, the `bezel` (case
   showing round the glass); and the `edge_thickness` (1.5 mm in from the outline) and `center_thickness`.
   Measure them on the photos (`rea-hw measure`) and cite the source. Model the cover glass at its real size (on a
   watch it covers almost the whole front inside a thin rim, with a printed black border round the active area),
   not at the display's active area.
8h. **What holds every part in place.** Each assembly step has `held_by` (`integration.retention` checks it on the
   meshes):
   - `base`: the first part only;
   - `captured`: a later part blocks its way out;
   - `snap`: a barb on flexible fingers clicks behind the wall it passes through, overlapping it by 0.1-0.4 mm.
     This is the usual way for side buttons pushed in from outside, which then cannot be pulled out;
   - `clip` or `screw`: a bought E-clip or screw, listed in `purchased` with its URL and in `held_with`, with its
     own assembly step. The case needs bosses for screws;
   - `adhesive`: a bought die-cut PSA in `held_with`, on a ledge of at least 1 mm all round. Cover glass and
     displays are usually bonded like this;
   - `press_fit`: 0.02-0.1 mm interference;
   - `solder`, or `strap_lock` for a band's latch.

   Put parts in an order that can really be built: a clip fitted from inside needs the back still open; nothing
   may pass through a part already in place.
8i. **Radio modules with a printed antenna** (ESP32 WROOM/MINI, nRF modules): the antenna end of the module sits at
   (or over) a board edge, with no parts within 5 mm of the antenna (`board.antenna`), and faces the case's RF
   window.
9. Record defaults you chose for anything ambiguous in `decisions` (nobody will answer questions).

Then run `$rhw gates . --stage scope` and fix until it passes. Do not read rea_hardware's source code;
everything the gates check is listed below.

## Format
Follow this worked example of a *different* product exactly in structure (field list: `$rhw spec-schema`):

```yaml
$spec_example
```

System example (`rea/system.yaml`, only for products made of several separately built units):

```yaml
$system_example
```
