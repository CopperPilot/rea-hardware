# rea-hardware for vehicles: design (mushak-e-scooter)

Status: draft for owner review, 10 Nov 2026. The first product is `mushak-e-scooter`, an original step-through electric
scooter in the class of a 3.5 kWh / 4.7 kW / 70 km/h commuter scooter. Decisions recorded with the owner are marked
**[decided]**.

## 1. Goal

Today rea-hardware turns photos plus a brief into a gated design: boards, enclosure, assembly and film. A vehicle needs
four more things:

- **A structure:** a welded tube frame plus sheet and machined parts, each with a manufacturing route.
- **A drivetrain:** a bought motor driving a 10:1 two-stage gearbox that we design, on a swingarm.
- **A wiring harness:** routed through the whole vehicle.
- **Physics:** dynamics, structure, powertrain and thermal behaviour, tested against Formula Student EV style events
  adapted to a scooter, each with a video.

The output is a manufacturable design package:
- PCBs for JLCPCB.
- Sheet-metal and machined parts for JLCCNC (sheet only: at most 800 mm long, 0.5-6 mm thick; no tube work).
- A frame fab pack for a local frame shop: tube spec, cut list, bend table, weld map and jig.
- A bought-parts list with 3D models.
- An assembly video.
- Simulation videos for every event. **[decided]**

## 2. Principles carried over

1. **The spec is the contract.** `rea/spec.yaml` gains a `vehicle:` section (section 5). Later stages change it only
   with a reason.
2. **Agents design, deterministic code decides.** All physics and fabrication checks are rea-hardware code (gates).
   Agents cannot edit them. Each failing check reports what to change and by how much. **[decided]**
3. **Every simulation is a test and a film.** Each run writes an HDF5 replay. A gate scores it, and a renderer makes the
   video. Frames are looked at before anything is released.
4. **Bought parts are modelled faithfully.**
   - Use the vendor's STEP file where one exists. Otherwise build from datasheet drawings, checked against photos.
   - Record each part's source and confidence.
   - Custom parts state their material, stock form and process. **[decided]**

## 3. Product baseline [decided]

| Item | Value |
|---|---|
| Layout | Step-through scooter; steel tube spine frame; flat floor; pack under the floor; duck-tail rear |
| Geometry targets | Wheelbase 1352 mm, seat 770 mm, ground clearance 160 mm, boot about 31 L |
| Wheels and tyres | 14" front with 90/90-14 tyre; 12" rear with 100/90-12 tyre; alloy rims |
| Suspension | 90 mm telescopic fork; 100 mm monoshock on the motor-carrying swingarm |
| Brakes | 220 mm front disc; 130 mm rear drum; combined braking (CBS) from the left lever |
| Drivetrain | Bought 48-60 V PMSM (QS 138-class mid-drive), about 4-4.7 kW peak, driving a 10:1 two-stage gearbox (catalogue module gears, re-bored and keyed, in a CNC housing) |
| Pack | 16S14P Molicel P45B 21700 cells: 57.6 V nominal, 67.2 V full charge, about 3.6 kWh, about 16 kg of cells |
| BMS | Our design: TI BQ76952 (16S) with a MOSFET pack switch, precharge, insulation monitoring and shutdown chain |
| Controller and charger | Bought Fardriver-class controller (CAN) and about 450 W charger module, in one enclosure we design |
| Our PCBs | BMS, vehicle control unit (interlocks, key, side stand, park assist, CAN gateway, throttle plausibility (APPS) and brake/power plausibility (BSPD) logic), 7" dashboard, left and right switch clusters, headlight / tail / indicator LED boards, charge port |
| Performance targets | 70 km/h top speed; 0-40 km/h in 4.7 s; 130 km range on the Indian Driving Cycle (IDC); 16° gradeability; kerb weight about 129 kg |
| Rider | 75 kg rider for all events; plus a 75 kg pillion (GVW about 280 kg) for braking, potholes and endurance |

**Voltage note.** A 16S pack is 67.2 V when full. Formula Student's 60 V DC line therefore puts it in the tractive
system (high-voltage) class, so the scrutineering gates apply the HV checks:
- precharge;
- insulation monitoring (IMD);
- discharge to below 60 V within 5 s;
- the tractive-system-active light (TSAL) indicator.

## 4. Architecture

```
rea/spec.yaml  (vehicle: geometry, masses, parts, frame members, joints, harness, tyre/motor/pack params)
   │
   ├── design agents (CopperPilot): boards (KiCad), frame + brackets + gearbox + body (CadQuery), harness routes
   │
   └── rea_hardware.vehicle  (deterministic; agents cannot edit)
        ├── model/      parameters → one VehicleModel (masses, inertias and hardpoints from the CAD, not hand-typed)
        ├── dynamics/   13-DOF symbolic multibody: chassis 6, steer, fork, swingarm, 2 wheel spins, rider lean, motor.
        │               Motorcycle Magic Formula tyres with relaxation length, enveloping 2D road contact,
        │               fixed-step solver, codegen
        ├── rider/      roll PID → steer torque; preview / pure-pursuit path follower; PI speed loop;
        │               VCU logic (APPS, BSPD, interlocks, shutdown) as a state machine in the loop
        ├── powertrain/ PMSM efficiency/flux map, inverter losses, gearbox mesh + churning, 2-RC battery model
        │               (Molicel P45B), BMS limits, regen; lumped thermal RC for windings, magnets, inverter, pack
        ├── structure/  3D Timoshenko beam + shell FEM (CalculiX once installed); static load cases,
        │               modal analysis, rainflow, IIW weld fatigue classes; gears to ISO 6336
        ├── fab/        per-part manufacturing route checks (tube bend radius and length, sheet thickness and
        │               flange, CNC access); weld and fastener inventory; frame fab pack
        ├── harness/    3D routes as swept splines: bend radius, clips, chafe and heat clearance, length;
        │               WireViz diagrams and BOM
        ├── events/     every test in section 6, each → HDF5 replay + metrics + pass/fail
        ├── lapsim/     quasi-steady lean-limited lap solver for endurance energy and parameter sweeps
        └── render/     HDF5 replay → pyvista (engineering view) or Blender/bpy (hero) + telemetry overlay → MP4
```

**Coupling.**
- Plain-Python fixed-step co-simulation: vehicle at 1 kHz, powertrain and thermal at 100 Hz.
- FMI (fmpy) only to import the cross-check models.
- Event sweeps run in a process pool across the 24 cores.

**Data.**
- `params.yaml` is generated from the spec plus the CAD (mass properties of every part).
- One HDF5 replay per run: time, body poses (quaternions), channels and events.
- `metrics.json` per event, read by the gates.

## 5. Spec additions (`vehicle:`)

- **`geometry`:** wheelbase, rake, trail, seat height, ground clearance, lean clearance target.
- **`parts[]`:** every rigid part, with mass from CAD, material, process (`tube_bend`, `tube_laser`, `sheet_laser_bend`,
  `cnc_mill`, `cnc_turn`, `fdm`, `mjf`, `bought`), stock form (for example tube 31.8 × 2.0 STKM 13A, CRC 3.0 mm) and
  vendor model source.
- **`frame.members[]`:** centre-line polyline, section, bends (CLR, angle), end cuts (fish-mouth), joints.
- **`joints[]`:** weld (type, size, length, FAT class) or bolt (size, grade, length, torque, thread engagement, locking).
  Every joint maps to an assembly step.
- **`suspension`, `steering`, `brakes`, `tyres` (MF parameter file), `motor` (map), `gearbox` (stages, module, teeth,
  face width, material), `pack` (cells, layout, thermal), `harness.runs[]` (from, to, gauge, route waypoints, clips).**

## 6. Scorecard: scrutineering + dynamic events (adapted from FS-Rules 2024)

Each line is a gate. Pass marks are proposals for the owner to confirm.

**Static / scrutineering**

| ID | Test | Pass mark |
|---|---|---|
| S1 | Dimensions | Wheelbase 1352 ± 10 mm; seat 770 ± 10 mm; ground clearance ≥ 160 mm at kerb + rider |
| S2 | Weight | Kerb ≤ 132 kg; front:rear split reported; centre of mass height reported |
| S3 | Lean clearance | No contact (footboard, stand, exhaust-free underside, panels) before 40° lean at static ride height |
| S4 | Tilt | Side stand holds on a 6° slope (uphill and downhill); centre stand stable; pack, battery tray and all mounted parts retain at a 60° tilt (FS IN.9) |
| S5 | Fasteners | Every bolt has size, grade (≥ 8.8 on critical joints), torque, thread engagement ≥ 1 × d (steel) or 1.5 × d (aluminium), and a locking method on critical joints; none missing from the assembly |
| S6 | Welds | Every weld has type, size and length; FAT class meets the fatigue result (S11); the jig has access |
| S7 | Steering and suspension | Lock-to-lock steer angle; zero free play by design (bearing preload specified); full fork and shock travel with no contact; tyre clearance at full bump with full steer |
| S8 | Brakes (static) | Lever ratios, pad and drum areas and line pressures give ≥ 1 g wheel-lock capacity front and rear |
| S9 | Electrical safety | Precharge time; discharge to < 60 V in ≤ 5 s; insulation ≥ 500 Ω/V (pack to chassis); shutdown chain (kill switch, BMS fault, IMD, BSPD, side stand) opens the pack switch; TSAL behaviour |
| S10 | Plausibility | Throttle (APPS): dual sensors, > 10 % disagreement for > 100 ms cuts torque; BSPD: hard braking with > 5 kW for > 500 ms opens the shutdown chain; brake + throttle overlap cuts torque; ready-to-ride chime (1-3 s) gated by stand up + brake + start |
| S11 | Structure | Static load cases at 2-up GVW: 3 g vertical bump, 1 g braking, 1 g cornering, pillion step-on. Stress ≤ yield / 1.5. Modal: first frame mode clear of wheel-hop and motor orders. Fatigue life ≥ 100,000 km on the derived road spectrum |
| S12 | Gearbox | ISO 6336 bending and pitting safety factors ≥ 1.4 / 1.1 at peak torque; mesh losses and gearbox temperature within limits on endurance |
| S13 | Rain / IP | Every electrical enclosure and connector rated ≥ IP65 (pack and motor IP67); no water path to connectors in the harness routes; simulated 120 s spray with the system active causes no shutdown |
| S14 | Harness | Every connection routed; bend radius ≥ 6 × cable OD; clips ≤ 200 mm apart; ≥ 25 mm from moving parts over full steer and travel; ≥ 50 mm from brake rotor and motor hot spots; lengths in the BOM |
| S15 | Manufacturability | Every part's route is valid: tube CLR ≥ 2 × OD and straight length between bends; sheet ≤ 800 mm at JLCCNC thicknesses; CNC tool access; assembly path collision-free with every nut and bolt placed |

**Dynamic events (each with a video)**

| ID | Event | Pass mark |
|---|---|---|
| D1 | Acceleration, 75 m | 0-40 km/h ≤ 4.7 s; 75 m time reported; no wheelie or traction loss beyond 10 % slip |
| D2 | Braking | 60-0 km/h within the ECE R78 / AIS-style distance, with and without CBS; stable (no lock-up when CBS is used) |
| D3 | Skidpad (15.25 m inner circle, figure eight) | Completes both directions; lean ≤ 40° with no hard-part contact; lap time reported |
| D4 | Autocross (about 1 km, D6.1 rules generator) | Completes without leaving the 3 m track; lap time reported |
| D5 | Endurance (about 22 km) + efficiency | At 45 °C ambient: no component past its limit (cells ≤ 55 °C, windings ≤ 150 °C, magnets ≤ 120 °C, inverter junction ≤ 125 °C); Wh/km and the FS efficiency factor reported |
| D6 | Range | IDC cycle range ≥ 130 km at 25 °C |
| D7 | Speed breakers | IRC:99 humps at 10-40 km/h, 1-up and 2-up: no bottom-out, no wheel lift > 50 ms, seat ISO 2631 vertical peak reported |
| D8 | Potholes | 100 mm deep × 500 mm wide at 20/30/40 km/h: no bottoming of fork or shock; frame loads go to S11 |
| D9 | Ride and vibration | ISO 8608 class B and C roads at 40 km/h: ISO 2631 weighted RMS reported against comfort bands; no resonance with motor orders |
| D10 | Stability | Weave and wobble damping positive from 5 km/h to top speed + 10 %; self-stable range reported |
| D11 | Gradeability and park assist | Hill start on 16° at GVW; park assist holds 5 km/h forward and 3 km/h reverse |
| D12 | Top speed | ≥ 70 km/h on the flat, 1-up |

## 7. Validation of the simulator itself

- **Bicycle benchmark:** reproduce the Meijaard 2007 benchmark-bicycle eigenvalues.
- **Motorcycle modes:** match the Sharp 2004 weave and wobble root loci with that paper's parameters.
- **Cross-check:** run the same manoeuvres on the TUM MBSim motorcycle FMU.
- **Sanity checks:** coast-down, bounce and pitch frequencies (1.2-2 Hz), steady-turn steer torque.
- **Beam FEM:** check against closed-form cantilever, frame and modal cases (CalculiX once installed).
- **Biggest risk: tyres.** No published Magic Formula data exists for 90/90-14 or 100/90-12 tyres. We scale the Sharp
  2004 sets, report sensitivity to ±20 % stiffness and grip, and keep a refit path from coast-down and steady-turn tests.

## 8. Pipeline integration

New spec section `vehicle:`, new gates (S1-S15, D1-D12) and new pipeline stages:

| Stage | Owner | What happens |
|---|---|---|
| scope | Agent | Spec plus vehicle baseline from photos and brief |
| architecture | Agent + gates | Layout, mass budget, hardpoints, cell layout, gear ratios; lapsim and quick checks |
| frame / mech | Agent | Frame members, brackets, gearbox, body panels |
| electrical | Agent | One per board |
| harness | Agent | 3D routes plus WireViz |
| physics | Deterministic | All events and structure; failures go back to the owning stage as fix prompts |
| integration | Deterministic | Assembly path, fasteners, collisions, harness clearances over full steer and travel |
| package | Deterministic | Fab packs (JLCPCB, JLCCNC, frame shop), bought-parts list, assembly guide |
| film | Deterministic | Assembly film plus one video per event, then the critic and owner review |

## 9. Phases (owner check-in after each)

| Phase | Contents |
|---|---|
| 0 | This document. Proofs of concept on a rough scooter: D1, D3 and D7 with videos; beam FEM of a rough frame (static + modal); pack and powertrain on the IDC with heat. Validation: bicycle benchmark, beam closed-form cases. Scorecard sign-off. |
| 1 | Architecture and packaging: frame layout, hardpoints, gearbox concept, pack layout, mass budget, lapsim targets |
| 2 | Frame, gearbox and body CAD with fab routes; structure gates |
| 3 | Electronics (BMS, VCU, dash, clusters, lights) |
| 4 | Harness and full assembly |
| 5 | Full event suite and iteration across all subsystems |
| 6 | Packages and films |

## 10. Risks

1. **Tyre parameters (above).**
2. **Frame, fork and swingarm stiffness:** these drive wobble and weave, so they come from the FEM, not guesses.
3. **Agent capability on large CAD:** the RK3588 experience shows big single tasks stall, so the work is split per
   member or part.
4. **Bought-part data gaps:** the QS motor and Fardriver controller maps need datasheets or test data; values are
   flagged until confirmed.
5. **Tooling:** CalculiX via a user-space conda install (no sudo); PyChrono is not used.

## 11. Decisions log

- **10 Nov, motor.** Option A, matching the reference: 16 Nm peak at the motor, two-stage 10:1 gearbox.
  - D11 (16° hill start) is judged 1-up (about 204 kg); the 2-up maximum grade is reported (about 13°).
  - The gearbox, swingarm and drive mounts are rated for 22.5 Nm at the motor, so more current can be allowed later.
  - The motor needs a 58 V winding that reaches at least 7,900 rpm. We are asking QS for phase resistance, Kv and
    peak torque.
- **10 Nov, scorecard.** Section 6 approved. Changes from the draft:
  - D7 speed breakers: a clean pass up to 30 km/h (no wheel lift over 50 ms, no bottoming). At 40 km/h the pass mark
    is only no bottoming and no loss of control.
  - S11 fatigue mission: 70 % solo / 30 % 2-up, ISO 8608 class C road, plus 2 IRC:99 speed breakers and one
    100 mm pothole per km. Target life is 100,000 km or more.
- **10 Nov, tyres.**
  - Front: CEAT Lyfe Max 90/90-14 52P. Rear: MRF 100/90-12 59J. Both bias-ply tubeless.
  - Pressures: 26/30 psi solo, 26/36 psi 2-up.
  - Peak friction: 0.8 dry and 0.45 wet. Painted markings (wet) 0.4; gravel and dust 0.35.
  - No paid papers and no physical tests. Parameters come from open literature, with uncertainty bands.
  - Safety-critical results must pass at the worst corner of the band: wobble and weave stability, braking, lean
    clearance, and peak loads into the frame. Every other result is reported across the band.
  - Priority: vertical stiffness and impact behaviour first (frame loads and fatigue), handling second.
- **10 Nov, bought parts.** Standard Indian scooter spares with published dimensions. Their models are tested against
  those dimensions and masses.
- **10 Nov, other parts.** Gears are catalogue helical, re-bored and keyed. The frame is IS 3074 / STKM 13A ERW tube,
  MIG-welded in a jig, e-coated and powder-coated.
- **10 Nov, charging and features.**
  - Charging: 450 W onboard, plus an optional 450 W offboard charger; IP67 AC inlet; no DC fast charging.
  - Dashboard: 7" with a Bluetooth link to the phone; no cellular.
  - Features: mechanical key, park assist, AutoHold, combined braking (CBS).
  - The final film shows every feature working.
- **10 Nov, simulation visuals.**
  - Event videos in the BikeSim/CarSim animator style, with Adams-style overlays (force vectors, CoM, section cuts)
    when explaining a result.
  - Renderer: pyvista with PBR materials, an HDR environment, shadows and reflections.
  - Real road surfaces (asphalt, painted IRC:99 hump, pothole, FS skidpad), with a toggle to a studio grid.
  - Riders: a generic 50th-percentile crash-test-dummy rider with an active upper-body lean DOF and glowing sensor
    markers, plus a pillion dummy.
  - Vehicle: the real frame and bought parts now; body panels when they exist.
  - Configurable views: panel transparency or section; frame stress, strain, fatigue or temperature; tyre forces;
    suspension travel; cameras; telemetry.
  - Uncertainty shown as ghost vehicles and shaded bands.
  - A render-quality checklist graded by the critic.
- **10 Nov, phase 1 review.**
  - Rear suspension matches the reference layout: 100 mm of wheel travel from a monoshock on a mid-swingarm mount
    (ratio about 0.45). The shock is a motorcycle-type monoshock with published stroke (about 45-50 mm). The frame's
    shock node is designed for that force from the start; the near-axle mount (ratio 0.86) and the 42 mm Ntorq-class
    shock are dropped.
  - Frame: 19 kg as built is acceptable. Add a "no permanent bend" target (SF >= 1.0 against yield) for the
    abuse case: 100 mm pothole, 20 km/h, 2-up, suspension bottomed.
  - Drive: compact two-stage gearbox with the motor near the axle (165 mm, 30 deg up); the higher rear unsprung
    mass goes into the dynamics. Gearbox mass 9.4 kg accepted for the prototype. Upgrade stage 2 now, so that
    22.5 Nm continuous also gives 100,000 km.
  - Grip band: +-10 % around each surface value (dry 0.72-0.88); safety-critical events pass at the worst corner.
  - Battery case: JLCCNC cuts and bends 5052 panels; a local shop TIG-welds the seams (IP67).
  - HV safety: scooter-grade, not full FS EV segmentation: one contactor, main fuse, precharge, BMS. FS HV
    segment and maintenance-plug rules are dropped. Precharge, discharge, insulation and shutdown checks stay in
    the scorecard as scooter-level safety checks.
  - Stability (D10): hands-off stability from 30 km/h upward. Below 30 km/h the rider model must hold a straight
    line and a slalom with normal steer effort.
  - Unpublished bought-part dimensions: swap to bought parts with published drawings, even if they are less
    common in India, so the rear hub spline, fork length and disc pattern are known.
  - Next: the electronics PCBs (BMS, VCU, dashboard, switch clusters, lighting, charge port, harness) and the
    body panels, in parallel, once phase 1 closes.
- **10 Nov, reference parity (supersedes the rear-suspension line of the phase 1 review).**
  - **Rear shock.** One near-vertical shock on the gear-case side, as in walk-around frames 08 and 09 and the
    owner's EL chassis render:
    - lower eye just behind the axle on the swingarm end;
    - top eye on the tail subframe mount box;
    - motion ratio about 1.0, so about 100 mm of stroke for 100 mm of wheel travel.

    It is an aftermarket scooter shock with a published eye-to-eye length, stroke and spring rate, and adjustable
    preload. Two earlier layouts are dropped:
    - the laid-down rev 5 proposal (ratio 0.42, 42 mm stroke);
    - the "mid-swingarm monoshock" description. That was an inference, and the images contradict it.
  - **Frame.** Rebuild to the reference EL layout:
    - one large down tube from the headstock to the floor;
    - two low floor rails, with a flat battery slab between them whose top face is at floor level;
    - a seat-frame hoop over the battery;
    - a rear riser to a tail subframe with a mount box, where the shock tops out.

    It is sized by the same checks: SF 1.5, 100,000 km weld life, the no-bend pothole case. The rev 4 truss is
    retired.
  - **Parity gate.** Renders from the reference viewpoints (side profile, front 3/4, rear 3/4, top-down, rear
    section). It checks:
    - measured dimensions and features against the spec and the images (wheelbase 1,352 mm, seat height 770 mm,
      ground clearance 160 mm, 14/12 wheels, shock vertical above the axle, pack low and flat, motor ahead of the
      rear wheel);
    - a side-by-side judge that scores each view against its reference.

    Any failure blocks the phase, unless the deviation is in the table below with a reason and the owner's approval.
  - **Styling (phase 2).** Match proportions and packaging: panel split lines, light positions and sizes, the 31 L
    boot, floorboard and seat. Use our own unbranded surfacing and graphics, with no reference marks.
  - **Deviations.** Keep a "deviations from reference" table (section 12) and show it at every phase check-in.
- **11-12 Nov, frame rev 7 (parity, HV connector, mass recovery, and dynamics).**
  - **Geometry and parity fixes (rev 7):**
    - Seat height raised to `769.7 mm` kerb static (`770 +- 10 mm` S1 target; reference cushion `787 mm`) with an
      upward-sweeping tail (`hp` `z = 650 mm` -> `te` `z = 745 mm` -> `tc` `z = 752 mm`).
    - Rear shock moved up (`+27.8 mm`) and aft (`46.0 mm`) on the right side (`[-5.0, -115, 280.0]` -> `[30.9, -115,
      621.6]` mm under the raised mount box at `z = 721.3 mm`), reducing forward lean from `15.0 deg` to `6.0 deg`
      with mean motion ratio `0.994` (`99.35 mm` stroke for `100 mm` wheel travel). Diagonal `hoop_brace` tubes
      removed; upright seat-frame hoop at `x = 455 mm` (`wa18`/`wa19`).
    - Steering head lengthened along the `26.0 deg` steer axis to `350 mm` (`z = 660.6..975.2 mm`, `+134.8 mm` top).
    - Battery pack lowered into the floor (`floor_z = 199.85 mm`, flat lid top at `z = 280.0 mm`, `+18.0 mm` vs
      `262.0 mm` rail centreline; kerb+rider ground clearance `161.3 mm` `slab.py` / `164.6 mm` `multibody` >= `160 mm`).
      The rev-6 raised HV box (`z = 362 mm`) is removed and all switchgear (`K_MAIN`, `F1`, `K_PRE`, `R_PRE`,
      `R_SHUNT`, vertical `mushak-bms`) is packaged inside the rear floor bay (`x = 411..455.8 mm`, `z <= 277.5 mm`)
      under the flat lid.
  - **HV connector (11 Nov):** Single 2-pole `Amphenol Excel|Mate S HVSL800022A16I` panel receptacle with built-in
    2-pin HVIL interlock mounted on the rear floor lid at `[436.0, -28.0, 280.0] mm` (behind the `x = 455 mm` hoop,
    under the hinged seat nose, away from feet and road spray; HVIL wired to `mushak-bms` `J7`), mated to an
    `HVSL800062A125` plug (`z <= 356 mm`) and `R = 60 mm` (`>= 5 x OD`) `25 mm^2` HV cables.
  - **Motor position and folded gearbox (12 Nov):** Motor moved back near the rear axle to `[68.9, 158.0, 278.6] mm`
    (`dx = +68.9 mm`, `dz = +36.2 mm` from the rear axle), measured from the calibrated `chassis_side_render.png`
    camera in `references.yaml`. Closed two-stage 10:1 helical gearbox folded into a triangular stage layout
    (`dMO = 78.0 mm` at `28.0 deg`, intermediate shaft `[20.6, 339.9] mm`, `a1 = 78 mm`, `a2 = 100 mm`, `9.22 kg`).
  - **Frame mass recovery and floor-loop abuse margin (12 Nov):** Frame lightened by `5.50 kg` (`21.50 kg` as built vs
    `27.00 kg` step-1 rev 7) using JIS G 3445 standard sections (`floor_loop` CHS `76.3 x 2.3`, `down_tube` CHS
    `76.3 x 2.0`, `hoop`/`riser` CHS `42.7 x 2.3` STKM13C, `seat_rail` CHS `48.6 x 2.6`, `pivot_cross` CHS `42.7 x 2.3`).
    Thickening only `floor_loop` from `76.3 x 2.0` (`20.69 kg` frame, `131.42 kg` kerb, bottomed pothole abuse
    `SF = 1.005`) to standard `CHS 76.3 x 2.3` (`+0.81 kg`) raises the bottomed 100 mm pothole abuse safety factor to
    `SF = 1.15` on the `10.8 kN` spec abuse load and `SF = 1.20` (`1.204` on `seat_rail_R`, `1.206` on `floor_loop`) on
    the D7/D8 bottomed road envelope, while keeping kerb mass at `132.43 kg` (`+0.43 kg` vs `132.0 kg`), S11 static SF
    `>= 1.66` (`>= 1.5`), road-peak SF `1.92` (`>= 1.5`), and worst-corner weld life `172,919 km` (`>= 100,000 km`).
  - **Dynamics and powertrain tuning (11-12 Nov):** Rider roll damping set to `1.1` (within `1.0-1.2`). Front fork
    retuned within catalogue options (`8.0 N/mm` per leg / `16.0 N/mm` pair, `240 N` preload, `900 / 1600 N s/m`
    bump/rebound damping) so D7 30 km/h speed-breaker front lift drops from `83-86 ms` to `0-13 ms` (1-up) and
    `0-33 ms` (2-up, `<= 50 ms` target) across all tyre-band corners. Controller peak phase current raised from
    `200 A_pk` (`16.0 Nm`) to `275 A_pk` (`22.0 Nm`, within the `22.5 Nm` 100,000 km gearbox rating and `450 A_pk`
    Fardriver ND72450 rating) so D1 0-40 km/h reaches `4.06-4.32 s <= 4.7 s` (`3.93 s` in the coupled electro-thermal
    powertrain sim), with D5 45 C 2-up endurance and all pack/motor/inverter thermal limits still passing.

## 12. Deviations from reference

| Item | Reference | Ours | Why | Impact | Owner |
|---|---|---|---|---|---|
| Cells and pack | Not published (3.5 kWh) | 16S14P Molicel P45B, 57.6 V, about 3.6 kWh | Cells and pack not published; P45B is open-data | Pack shape follows the reference flat floor slab (`top_face_z = 280.0 mm`, `+18.0 mm` vs rail centreline) | approved 10 Nov |
| Bought parts | Ather OEM parts | Indian spares or aftermarket with published drawings | Owner decision 10 Nov: no measuring, published drawings only | Small visual differences at the wheels, fork and shock | approved 10 Nov |
| HV safety | Not published | Scooter-grade (contactor, fuse, precharge, BMS, 2-pole HVSL800022A16I + HVIL) | Owner decisions 10-11 Nov | All switchgear under the `z = 280 mm` floor lid; HVSL800022A16I receptacle at `[436, -28, 280] mm` under the seat nose | approved 10 Nov |
| Rear shock | Single near-vertical shock, gear-case side | Öhlins STX 36 HO 227 (one of the Dax 125 pair): 343.5 mm eye-to-eye, 99.5 mm stroke, 60360-08 progressive spring 31-35 N/mm, 200 mm free, preload 0-17 mm (Öhlins datasheet + mounting instruction) | Only scooter-class shock found with a published stroke >= 95 mm at 320-360 mm; Indian OE/aftermarket shocks publish no stroke | Piggyback reservoir beside the body; MR = 0.994 (`99.35 mm` stroke for `100 mm` wheel travel); eye sleeves 10/13.9/20 taken from the STX 36 scooter kit (HO 545), not printed for HO 227; mass not published | approved 12 Nov |
| Rear wheel and hub | Integral drum, splined hub | Honda Grom/MSX125 2014-20 front wheel (12 x MT2.75, 4 x M8 disc bosses on PCD 78, 58 mm spigot: NG/Galfer disc data) + our JLCCNC drive hub with 130 mm iron-lined drum and DIN 5480 N20x1.25x14 spline | Jupiter hub spline unpublished; no 12" wheel publishes its spline; a bolt-on interface makes the spline known by construction | Drum mid-plane moves 58 mm towards the gear case (y 76.5, was 18.5); gearbox output shaft is W20x1.25x14 + M16x1.5; Grom hub width and face offset still estimates. Alternative: Vespa 3.00x12 ET20 5x86 rim keeps the drum position but needs a 110/70-12 rear tyre | approved 12 Nov |
| Front wheel, disc, caliper | Not published | Honda PCX125/150 2018-20 front wheel (14M/C x MT2.15, 6201) + 220 x 3.5 disc on 4 x M8 PCD 125 (Galfer DF144V) + Stage6 R/T MK2 radial 4-piston caliper (82 mm M8) on our bracket to 42 mm axial fork lugs | Aerox hub pattern and SR caliper spacing unpublished | Hub width, disc-face offset and the SR fork lug spacing (42 mm assumed from the Stage6 adapter) are estimates | approved 12 Nov |
| Front fork | Not published | Aprilia SR 125 fork, estimated geometry kept (30 mm stanchions, 600 mm axle-to-bridge, c2c 170, offset 35); progressive aftermarket fork spring `8.0 N/mm` per leg (`16.0 N/mm` pair), `240 N` preload, `900 / 1600 N s/m` damping (`fork_oil_cc_per_leg: 85`) | No free dimensioned drawing of any scooter fork found (Stage6 R/T MK2 and NCY publish only length / stanchion / axle); `8.0 N/mm` per leg + `240 N` preload keeps D7 30 km/h front wheel lift `<= 33 ms` (`<= 50 ms` target) across the tyre band | Frame headstock (`350 mm` along `26.0 deg` steer axis) and trail rest on fork length/offset estimates until a fork is measured | approved 12 Nov |
| Handlebar, stands, levers, switches, mirrors, seat | Not published | Aprilia SR / Hero / Honda / Varroc estimates kept | No published drawing for any of these parts or for a substitute with the same mating interfaces | Stand pivots, bar clamp and seat hinge positions are estimates; none carries suspension or steering loads | approved 12 Nov |
| Rear shock lean and top eye (frame rev 7) | Vertical (lean ~1.6 deg), lower end ~55 mm behind the axle, top eye on the tail box at about x -50, z 643 (left side in EL render; right side in walk-around photos) | Right side (owner 10 Nov night), lower eye 5 mm behind the axle (`[-5.0, -115, 280.0]` mm), top eye moved up `+27.8 mm` and aft `46.0 mm` to `[30.9, -115, 621.6]` mm under the raised tail mount box (`[30.9, +-105, 721.3]` mm), leaning `6.0 deg` forward (was `15.0 deg` in rev 6) | Putting the top eye further aft at `x = -50` raises the mean motion ratio above `1.05` (`> 105 mm` of shock stroke needed for `100 mm` of wheel travel, exceeding the `99.5 mm` HO 227 stroke). Keeping the `6.0 deg` top mount at `[30.9, -115, 621.6]` mm preserves a `0.994` mean motion ratio (`99.35 mm` stroke for full `100 mm` rear wheel travel) | Near-vertical (`6.0 deg`, well inside the `<= 20 deg` parity tolerance); remaining visual offset of the shock (`50 mm` forward at the lower eye, `81 mm` forward at the top eye) and tail mount box (`x = 30.9 mm` vs `x = -50 mm` in the reference) is kept intentionally to preserve full `100 mm` rear wheel travel | approved 12 Nov |
| Floor rails (frame rev 7) | Two low rails, visually ~40-60 mm; floor reads narrower | CHS 76.3 x 2.3 (JIS G 3445 STKM13A, lightened from 76.3 x 2.8 in rev 6; `down_tube` CHS 76.3 x 2.0) at y +-192 (460 mm over the rails), U-bent round the front (CLR 155) | The rails alone carry the backbone moment (the pack is rubber-mounted); thickening `floor_loop` from `76.3 x 2.0` (`SF = 1.005`) to `76.3 x 2.3` restores the bottomed 100 mm pothole abuse safety factor to `SF = 1.15` on the `10.8 kN` spec abuse load and `SF = 1.20` (`1.204` `seat_rail_R`, `1.206` `floor_loop`) on D7/D8 while keeping kerb mass at `132.43 kg`. Width: the 16S14P flat slab (`315.6 mm` over its side mounting flanges) plus clearance sets `y = +-192 mm` | Visually wider/larger-OD floor rails than the reference, while cutting frame mass by `5.50 kg` (`21.50 kg` as built vs `27.00 kg` step-1 rev 7) and keeping kerb mass at `132.43 kg` with `SF >= 1.15` bottomed-pothole abuse margin | approved 12 Nov |
| Hoop-to-pivot braces (frame rev 6) | Open upright seat-frame hoop at the rear of the battery bay (`wa18`/`wa19`), no diagonal braces | Removed in rev 7: upright unbraced hoop at `x = 455 mm` (`hl` `[455, +-192, 262]` -> `hp` `[455, +-135, 650]`, CHS `42.7 x 2.3` STKM13C) | Moving the motor back to `[68.9, 158.0, 278.6]` mm and upgrading the upright hoop/riser to `CHS 42.7 x 2.3` STKM13C allows the diagonal `hoop_brace` tubes to be deleted while keeping bottomed abuse `SF = 1.20 >= 1.0` (`1.15` spec load), road peak `SF = 1.92 >= 1.5`, and weld life `172,919 km >= 100,000 km` | Resolved in rev 7 (matches reference open under-seat triangle) | approved 11 Nov |
| Tail length (frame rev 6) | Tail rails end at about x -100, sweeping upward | Seat rails sweep upward (`+9.55 deg`) from `z = 650 mm` (`x = 455`) to `z = 745 mm` at `x = -110`, tail loop to `x = -150, z = 752 mm` | Matched to the reference tail length and upward sweep (`769.7 mm` kerb static seat height) | Matches reference tail profile | approved 11 Nov |
| Pack switchgear box | Flat floor-level pack top face with connector under the seat front (`wa04`, `wa18`) | Raised HV box removed in rev 7: all switchgear (`K_MAIN`, `F1`, `K_PRE`, `R_PRE`, `R_SHUNT`, `mushak-bms`) packaged inside the rear floor bay (`x = 411..455.8 mm`, `z <= 277.5 mm`) under the flat `z = 280.0 mm` lid; single 2-pole `HVSL800022A16I` receptacle at `[436, -28, 280] mm` (mated plug `z <= 356 mm`) behind the `x = 455 mm` hoop | Eliminates the rev-6 `+100 mm` raised HV box so the pack top face sits at `z = 280.0 mm` (`+18.0 mm` vs `262.0 mm` rail centreline, within `+-30 mm` parity tolerance) while keeping the `HVSL800022A16I` receptacle protected under the hinged seat nose | Resolved in rev 7 (`pack_top_at_floor` PASS at `+18.0 mm`; `wa04` port box overlaps `0.45` IoU with our rear-right `HVSL800022A16I` connector) | approved 11 Nov |
| Steering head and downtube neck gussets (frame rev 7) | Stamped sheet-metal neck gussets and bracketry around the steering head and upper front downtube (`wa01`, `wa05`, `wa15`–`wa17`) | Machined `48.6 x 5.1 mm` STKM 13A steering head tube (`350 mm` along the `26.0 deg` steer axis, `z = 660.6..975.2 mm`) joined to the single central `CHS 76.3 x 2.0` front downtube with `4.0 mm` triangular weld gussets (`J01a`) | Single large-OD downtube + triangular weld gussets pass S11 static (`SF 1.66`), weld fatigue (`172,919 km` at `J01a` worst tyre corner), and head lateral/torsional stiffness (`214 N/mm`, `0.98 kNm/deg`, D10 hands-off stable from `30 km/h`) without stamped sheet-metal shells | Simpler jig-welded tubular neck; visually narrower around the steering head and upper downtube than the reference's stamped gusset cluster | approved 12 Nov |
| Body panels, boot tub, and lamp cowls (phase 2) | Full injection-moulded body panels, enclosed 34 L under-seat boot tub, wide multi-reflector headlamp cowl, and wrap-around tail lamp (`finished_3q`, `boot_space`, `headlight`, `taillight`) | Phase-1b structural chassis with translucent glass stand-in panel envelopes, open tubular under-seat volume, and compact bought-part lamp pods | Body panels, under-seat boot tub, and custom lamp cowls are scoped to Phase 2 (`DESIGN.md` s8/s11) once the Phase-1b chassis, pack, and dynamics sign off | Phase-2 views (`finished_3q`, `boot_space`, `headlight`, `taillight`) show stand-in envelopes until Phase-2 body tooling is added | pending (phase 2 scope) |
| Peak motor torque and phase current | 16 Nm peak at the motor (`DESIGN.md` s11, 10 Nov) | `22.0 Nm` peak at the motor (`275 A_pk` controller phase current on Fardriver ND72450, up from `200 A_pk` / `16.0 Nm`); `4.7 kW` mechanical power cap and `100 A` DC bus limit unchanged | At `16.0 Nm` (`200 A_pk`), `0-40 km/h` takes `5.07 s` (powertrain) / `5.19-5.30 s` (multibody), missing the `<= 4.7 s` D1 target (`DESIGN.md` s6). Raising peak phase current to `275 A_pk` (`22.0 Nm` below the `2,040 rpm` corner speed) brings `0-40 km/h` to `3.95 s` (powertrain) and `4.05-4.31 s` (multibody across all 4 tyre-band corners) while staying within the `22.5 Nm` 100,000 km gearbox rating (`120,122 km` ISO 6336 life at `22.5 Nm`), `450 A_pk` controller rating, and all 45 °C thermal limits (`52.8 °C` cell / `102.7 °C` winding in 1 h back-to-back launches; D5 endurance unaffected) | Meets `D1 <= 4.7 s` across the tyre band with zero hardware changes (controller parameter `i_phase_max_a = 275 A_pk`) | approved 11 Nov |

**Rule (owner, 10 Nov): visual parity never replaces the simulations.** A phase passes only when both of these hold:
- **Parity:** the parity gate passes.
- **The full simulation scorecard passes on the same model:**
  - structure: static safety factors, weld fatigue, the no-bend abuse case, modes and stiffness;
  - dynamics: D1-D12 over the tyre band, including suspension travel, bump-stop use and frame compliance;
  - powertrain and pack thermal;
  - assembly feasibility.

Every geometry change made for parity re-runs the affected simulations. The phase report shows the parity sheets
next to the simulation results and videos, with before/after numbers for each change.

**Decision (owner, 10 Nov night): rear shock side.** One shock on the vehicle's RIGHT side. The gear case and motor are
on the LEFT. This follows the real photos: chassis_internal and walk-around frames 01-16 show the right side, with the
shock beside a plain wheel face. The owner's EL render (left side, shock beside the gear case) is treated as a
different variant for this one feature. This supersedes "on the gear-case side" above.

## Running the vehicle code on another machine

Nothing in `rea_hardware.vehicle` is tied to the build server's disk. Install with the `vehicle` extra (it carries
everything the modules import: sympy, numba, h5py, rainflow, matplotlib, pyvista, imageio, cadquery-ocp) and say
where things are:

| Variable | What | Default (the build server) |
|---|---|---|
| `REA_RUNS_ROOT` | folder holding `mushak-phase0`, `mushak-phase1`, `mushak-phase1b` | `/media/NG/rea-hardware/runs` |
| `MUSHAK_RUNS` | the current phase's folder, if it is not `$REA_RUNS_ROOT/mushak-phase1b` | |
| `REA_VEHICLE_REFERENCES` | reference photos for the parity gate (`parity/references.yaml` `root`) | `~/Projects/rea-hardware-inputs/e-scooter` on the build server |
| `REA_ASSETS` | HDRIs and textures for the films (`render/assets.py`) | `/media/NG/rea-hardware/assets` |
| `REA_CCX` | CalculiX binary; otherwise `ccx` on `PATH` (`apt install calculix-ccx`) | `/media/NG/rea-hardware/envs/ccx/bin/ccx` |
| `REA_PARTS_EXPORT` | bought-part meshes for the renders | `$MUSHAK_RUNS/parts` |
| `REA_SCRATCH` | `rea-hw robot rl-train` checkpoints | `/media/NG/rea-hardware/scratch` |

```bash
uv run --extra vehicle python -m rea_hardware.vehicle.mass        # any of the vehicle modules
REA_RUNS_ROOT=/data/results uv run --extra vehicle pytest tests/vehicle
```

Result files record absolute paths to other results (the stiffness export a model reads, the frame a simulation
used). They were written on the build server; `vehicle/paths.py: relocate()` maps them into the current
`REA_RUNS_ROOT`, so a copied results folder works without editing the files.
