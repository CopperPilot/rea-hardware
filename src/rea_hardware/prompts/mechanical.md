# Phase: MECHANICAL (enclosure, in parallel with the electrical agent)

Design the enclosure for the product in `rea/spec.yaml` (read it first; it is the contract) so it
looks like the attached photos. Do not touch `hardware/` (another agent owns it).

Port openings are centred on each connector's mouth **as its 3D model places it** (`integration.ports` fires rays from the mouth outward: any that hit the case fail). Cable routes stay at least 1 mm inside the case, behind panels and bezels, never along an outer edge (`integration.cables`).

Write `case/generate_case.py`: a parametric script that reads all numbers from `rea/spec.yaml` (use
`rea_hardware.cad.board_frame()`), builds every part in `enclosure.parts` with `rea_hardware.cad`
(manifold3d booleans: `rounded_box`, `slot`, `hole`, `edge_cut`, `button_cap`, `standoff`, `grooves`,
`loop` for straps/lanyards/handles, `bend` to curve a body to a wrist/arm, `loft` for tapered/bevelled/
domed bodies through rounded-rectangle sections, `wedge` for sloped desk products, `hull` to blend shapes,
`export`). Match the photo's form, not just its footprint: a box is never the answer when the product tapers,
slopes, or has broad bevels and writes watertight STLs to the listed `case/out/*.stl` paths, in the world frame
(X right, Y up, Z out of the board front; board at X 0..W, Y -H..0, Z 0..t). Read
`$python -c "import rea_hardware.cad as c; help(c)"` for the API. Run it with `$python case/generate_case.py`.

Requirements:
- The outline's plan-view corners at `envelope.corner_radius_mm` (`fidelity.dims` measures them). If a board
  corner does not fit inside, the board changes (clip or radius its corner), never the case: tablet i1 cut 14 mm
  corners to 5.2 mm so a board corner fitted.
- An opening for every must_match feature that is a display/button/port/switch/sensor/led, at its size and
  position (`mech.openings` measures front/rear sensor, LED and window openings against `size_mm`) (front view maps to world via `envelope.front_origin_world_mm`). Buttons sit over their
  switches from `board.placement` and travel freely in their bores.
- If the spec has `sub_boards`, their populated boards are separate parts (`pcba:<id>`) placed by their
  world transforms; enclose each one as the photos show (e.g. a keyboard case, a mouse shell).
- Clear the PCB and its components (`board.max_component_height_mm` until the KiCad board exists;
  after that, the real export at `build/rea/pcba-*.stl`), the purchased parts, and each other, by at
  least `enclosure.clearance_floor_mm`; parts listed in `may_touch` may rest on each other.
- The assembly order in `spec.assembly` must work: each part travels along its direction into place
  without passing through anything installed before it.
- Overall size within the envelope (parts with `in_envelope: false`, like straps, may extend beyond it);
  surface details (grooves, chamfers) that make it look like the photo.
- Do not add visible controls, openings or markings that the photos do not show (a button or LED cutout
  on a face the photo shows as plain is a fidelity error); put such controls where the product hides
  them (under a strap, on an edge, or use the IMU for taps). Curved products (wrist-worn) use `bend`.
- Make every part manufacturable by its `process` (`mech.dfm` checks walls >= the process minimum - 0.8 mm
  for FDM/MJF/CNC aluminium, 0.6 mm SLA - and the build/stock size). CNC parts need tool access: no fully
  enclosed internal cavities, internal corner radii >= 1 mm.
- Keyboards: one keycap per key in the real layout (`cad.keycap(width_u, at=..., emboss=False)`), and every
  legend in a separate STL (`cad.keycap_legend(legend, at=..., w_u=...)`, unioned) set as that part's `decor`
  so it renders in a contrasting colour (`decor_color`). Same-colour embossed legends are unreadable.
- Hinged products (`articulations` in the spec): build every part closed; leave hinge clearance (round the
  lid's hinge edge or add a gap) so the swing to `open_deg` clears the base - the gate swings it in steps.
  Model the cable path through the hinge: a hollow hinge barrel or a hinge cover with a channel, so the display
  and camera harnesses pass from base to lid without ever being visible (`integration.cables` checks sight lines
  in the closed and open poses).
  A laptop: the base (bottom shell + top deck with keyboard well and trackpad window) lies flat, keyboard up;
  the lid (back cover + display bezel, display panel and webcam inside) lies closed on top, screen facing down.
  Closed, the lid's TOP edge (webcam, lid magnet) is at the FRONT of the base, away from the hinge; the edge at the
  hinge becomes the bottom bezel when it opens. Check `render-iso.png` (open): the webcam must sit above the screen.
- Bought parts with a `model` in the spec: build each one with `rea_hardware.cad` from the drawing cited in its
  `dims_source` (outline, tabs, holes, connector tail; seated at `position_mm`, filling `dims_mm`) and write it
  to that path; `decor` files (key legends with `cad.text`, one per key at its real position) sit on top of the
  model. These make the collision checks real: a keyboard module's tabs and tail must clear the deck and board.
- Actuators (`spec.actuators`): each button cap has a stem/plunger that rests within its switch's travel of the
  switch actuator and touches it when pressed, sliding in a bore along the switch's axis; a crown is a cap on the
  encoder's shaft (a bore that fits the shaft), coaxial with it; windows and light pipes sit on their sensor's axis
  within range. Check `$rhw gates . --only integration.actuators` once the boards exist.
- Cables: you own `cables[].route` and `length_mm` (not the ends). Route each one through free space (the
  gate samples it every 2 mm against every wall and part, and a flat cable across its whole width, the boards'
  components included), add waypoints around obstacles, and check `$rhw gates . --only integration.cables` once the
  boards exist. A flat cable leaves each socket straight along its mouth, keeps one width direction (the sockets'
  long axes) and runs straight for its stiffeners before bending.
- Cameras: the lens window clears the datasheet's full field of view from the lens front (`integration.camera_view`).
  The Raspberry Pi AI Camera is modelled from its product brief in `rea_hardware.parts.ai_camera(center, z_underside,
  rot_deg)`: export its `.solid` as the purchased model and copy `.purchased_fields()` (box, connector with mouth,
  long axis, contact face and pin 1, lens) into the spec; use `.holes`, `.socket_rect` and `.outline_rect` for the
  spacers, keepouts and height zones. Do not draw your own.
- Nothing internal crosses the outer skin (`integration.containment`): a bought part with no `model` is its square
  `dims_mm` box, and its corners poke out through rounded case corners. Model it to follow the corner radius, or
  shrink/move it. Only keys, windows, lenses, actuator parts and parts tied to a feature (or `exposed: true`) show.
- A bought band (`role: strap`, `process: purchased`) is modelled as the real product from its listing: two straps
  with their connector bars, buckle and keeper loop - not a closed ring. Each lug has a channel that captures the
  band's connector bar (a slot with an undercut, open only along the slide axis): `mech.assembly` nudges the band
  1 mm across the slide axis and it must hit the case every way, or it is not held.
- A loop band (`band:` in the spec): build the puck as its own closed body, the clasp frame as a rigid frame
  with rails it slides along (`slide_direction`), and the band as one closed `cad.loop` round a `band.wrist_mm`
  wrist (circumference -> radius = C / 2 pi, plus a few mm for the knit), passing through the frame and under the
  wrist. Give it a woven texture (`grooves`) and its real colour, opaque. `integration.band` puts a wrist cylinder
  under the sensor window: the band and puck must not cut into it, and the band must come within 8 mm of it all
  the way round. The charger is a separate part whose pins land on the puck's contacts.
- Model how each part is held, as the spec's `held_by` says (`integration.retention` checks it):
  - a snap button has 2-4 flexible fingers (slots in its stem) with a barb that sits just behind the wall's inner
    face, 0.1-0.4 mm bigger than the hole. Pushed in from outside, the fingers flex and click; pulled, the barb
    catches;
  - a bonded part sits on a ledge at least 1 mm wide all round;
  - a screwed part has a boss with a pilot hole under each screw;
  - a captured part is trapped by the part assembled after it.
- Orientation sanity: the front of the product faces +Z. A wrist strap wraps *behind* the body (towards -Z)
  around the wrist, joining the body's two ends along its long axis; it must not cover any port or opening.

Check: `$rhw gates . --stage mechanical` until it passes; `$rhw render .` writes `docs/render-*.png`
and `docs/compare-*.png` - look at them next to the input photos and fix what does not match.
Reply with a summary and the final gate output.
