# humanoid-oss in rea-hardware (`src/rea_hardware/robot/`)

This is the first slice of the humanoid capability. It covers the robot model from the humanoid-oss SPEC, a
MuJoCo simulation with actuator envelopes, one scenario and log format for sim and hardware, and the Tier 0 gates
in simulation. It builds on the shared machine core (`docs/machine-core.md`).

```
pip install -e '.[robot]'          # mujoco
rea-hw robot tier0 [--variant rs03|rs04] [--trials N] [--quick] [--logs]   -> build/robot/scorecard.json + .md
rea-hw robot mjcf  [--variant rs03|rs04] [--out FILE] [--fixed-base]       -> the generated MJCF
```

`--variant rs03` is SPEC Option A (RS03 at every 60 N·m joint). `--variant rs04` is Option A+ (RS04 at knees and
hip pitch). `rea-hw robot tier0` exits 0 when the card passes and 1 when a gate fails.

## Model (`data/humanoid_oss.yaml` -> `description.py` -> `mjcf.py`)

Nothing is copied from Unitree model files. The model uses no meshes, URDF or MJCF from Unitree. Numbers come
from SPEC.md and its research files, and every parameter carries the SPEC tag (C / P / I / O / Prop). Values
the research does not give are tagged **U**: they are named placeholders until CAD exists. Examples are how the
291 mm thigh splits between the hip pitch, roll and yaw origins, the waist and shoulder heights, the structural
mass split per link, and the rotor inertia.

- **26 joints** in SPEC section 3 order: index, name, axis, range, URDF effort / velocity. The left side is
  written once and mirrored. The hip-pitch axis is rolled 25° and the shoulder-pitch axis 15° (C). The sign of
  the roll is I.
- **Links** are primitives: capsules, boxes and spheres. Each link's inertial is the sum of its mass items
  (machine/mass.py), written explicitly into the MJCF:
  - the link's share of frame + covers (6.5 kg nominal, 5–8 kg, SPEC 4);
  - the actuators it carries: cylinders on the joint axis, carried by the parent link of their joint; the two
    ankle RS06 sit on the shank at 96.5 / 162.8 mm below the knee (C);
  - battery (1.735 kg, 12S 6 Ah) and electronics (2.0 kg lumped), in the torso and head.
- **Mass**: 29.91 kg (rs03) and 32.15 kg (rs04), ranges 27.3–32.5 and 29.5–34.8 kg. These match the SPEC 4
  midpoints 29.9 / 32.2. Height at zero pose is 1230.5 mm.
- **Actuators** RS03 / RS04 / RS05 / RS06 (`machine/actuator.py`):
  - from the research: peak and rated torque (C); no-load speed at 48 V scaled linearly to the bus (44.4 V
    nominal, 36 V empty, I); Kt and currents where published.
  - torque-speed envelope: peak torque up to `knee_fraction` × no-load speed, then a linear fall to zero
    (I, 0.5). Vendors publish no curve.
  - the MuJoCo ctrlrange is the peak torque. The speed envelope is applied every step in `sim.py`.
- **Ankle**: two RS06 per ankle drive the pitch and roll joints through an *equivalent linear linkage*. Each
  motor is a MuJoCo fixed tendon over (ankle_pitch, ankle_roll) with coefficients (d_p / r, ±d_r / r):
  r = 13.6 mm crank, d_p = 21 mm, d_r = 14 mm (I, SPEC 3.1).
  - So `tau_pitch = 1.544 (tau_A + tau_B)` and `tau_roll = 1.029 (tau_A − tau_B)`. That is 111 / 74 N·m with
    both motors at peak (SPEC 3.1).
  - The map is small-angle, at the neutral pose. Rod angle changes over the stroke are not modelled.
  - T0.2 reports the crank angles the map needs at the pitch × roll corners. It needs −92.6° against the R1
    envelope of −80.2°, which feeds SPEC Open Q8.
- **Contacts**: every robot geom collides with the floor, none with each other. Self-collision needs CAD.
  - Friction 0.8 (Prop), elliptic cones with impratio 10. This stops MuJoCo's soft-contact creep under a
    standing load.

## Controller interface (`controller.py`)

Scenarios call a `Controller`: `reset(state, params)` once, then `__call__(state) -> JointCommand` every tick
(1 kHz). `RobotState` holds only what hardware also has:
- joint q / q̇ from the encoders;
- base pose and twist from the state estimator;
- the gravity vector from the IMU;
- per-foot normal force and the CoP of both feet. The CoP needs three or more load cells per foot; the owner
  chose per-foot contact sensors.

`JointCommand` is the per-joint MIT law the RobStride drives run: `kp (q_des − q) + kd (q̇_des − q̇) + tau_ff`.
The backend maps joint torque to the 26 motors and clamps each one to its envelope. It logs both the demand
(`tau_cmd`, `motor_tau_cmd`) and the delivered torque (`tau`, `motor_tau`). Actuator sizing therefore sees the
demand even when a motor saturates.

Two controllers exist so far:
- `HoldController`: a fixed PD posture.
- `stand.StandController`: quasi-static balance for Tier 0. It works in three layers:
  1. a kinematic reference posture keeps both feet pinned and servoes the COM and the upright torso;
  2. the COM target leans by the low-pass of (COM − CoP), which is the static push or tilt moment, so the CoP
     returns to the centre of the feet;
  3. stiff joint PD tracks the reference, plus a gravity / contact-wrench feed-forward split between the feet
     by weighted least squares.

  It does not step. Its gains are proposals. Tier 0 tilt and push numbers are what this controller achieves:
  a lower bound for a better one.

Two walking controllers implement the same protocol and are scored on the same scenarios (Tier 1 below). Both
read the commanded velocity (vx, vy, wz in the heading frame) from `state.extra['cmd_vel']`.

### Controller A: footstep MPC + whole-body QP (`mpc.py`, `wbc.py`, `walk_mpc.py`)

- **Planner** (`mpc.py`): linear inverted pendulum MPC after Herdt et al. 2010. Decision variables: COM jerk
  over 24 samples of 50 ms (1.2 s) and the next footsteps. Cost: jerk, velocity tracking, ZMP centring, footsteps
  near nominal. Constraints: ZMP inside the (shrunk) stance foot, each footstep inside a kinematic box relative to
  the previous foot, and the COM within `reach_x` = 0.28 m (along the foot) of its support foot, which keeps the
  plan inside the 0.6 m leg. Solved with quadprog every 10 ms from the measured COM state. When a push makes it
  infeasible, the ZMP / reach rows are dropped first; the footstep kinematics stay hard.
- **Gait** (`walk_mpc.py`): stand, start (0.35 s double support), steps of 0.38 → 0.26 s single support (faster
  with speed) + 0.06 s double support, stop back to stand. The COM height drops from 0.66 to 0.60 m with speed.
  Footstep yaws follow the planned heading at touchdown; the heading may lead the feet by 0.6 rad. Swing feet follow
  a re-planned minimum-jerk path to the latest footstep (frozen at 75 % of the swing) plus a 7 cm height bump, then
  descend until the per-foot sensor reads > 40 N. The command is rate-limited (0.8 m/s², 1.5 rad/s²).
- **Whole-body QP** (`wbc.py`): ddq (32) and 3-D forces at the four sole corners of each stance foot. Exact
  floating-base dynamics; friction pyramids (μ 0.6); every motor inside its torque–speed envelope at the present
  speed and bus voltage (ankle pitch / roll mapped to motors A / B). Tasks: COM (MPC reference + PD, weight 300),
  pelvis and torso orientation, stance feet fixed, swing foot, posture. The drives get the QP torque as tau_ff with
  kd 0.5 (kp 0). Solved every 1 ms; about 0.6× real time in Python.
- **What it does** (sim, rs03): walks straight up to about 1.25–1.3 m/s held (1.5 m/s commanded is not held;
  above that it falls); turns in place and on 1 m circles at 0.5 m/s. Lateral pushes while walking are its weak
  point. Numbers per event are in the Tier 1 cards.

## Scenarios, log and metrics

- **Scenarios** (`data/scenarios/t0_*.yaml`, `machine/scenario.py`) describe what is done and how it is judged,
  never how a backend does it: params, trials, randomisation ranges, and criteria tagged C / O / Prop.
  T0.3, T0.6, T0.7 and T0.8 are `status: stub` with `needs:` (walking controller, power models, hardware).
- **Log** (`log.py`, `machine/runlog.py`): one `.npz` per run.
  - Channels: joint q / q̇ / demand / delivered torque; motor demand / delivered / velocity / phase current;
    base pose and twist; COM; foot forces and positions; CoP; gravity (plate tilt); external force; bus
    voltage / current / power.
  - Schema version 2 adds `motor_temp` (first-order winding model), `motor_temp_burst` (two-node model),
    `motor_loss` (copper loss) and `cmd_vel` (commanded velocity).
  - In sim the bus is a fixed voltage source. Bus power comes from the actuator electro-thermal model below.

## Actuator electro-thermal model (`machine/actuator.py`, `electro_thermal` in the YAML)

The owner asked for estimates of the RobStride data that is not in the research, each with a band and a source.
Reading the RobStride CN spec overview (2026-10-09) showed that more is published than the SPEC assumed:

| Item | RS03 | RS04 | RS06 | RS05 | Tag / source |
|---|---|---|---|---|---|
| Phase resistance, per phase at 25 °C (Ω) | 0.195 (0.175–0.215) | 0.080 (0.072–0.088) | 0.115 (0.104–0.127) | 1.36 (1.22–1.50) | C: line R ±10 % in the CN overview p19/23/31/27; per phase = line / 2 (I: checked against Synapticon ACTILINK-JD, which uses motors with the same Kt) |
| Kt, output (N·m/A rms) | 2.36 | 2.1 | 1.09 | 0.94 | C, EN manuals (RS05 Kt was thought unpublished; it is in its manual p11) |
| Rated / peak current | 13 / 43 A pk | 27 / 90 A pk | 14.3 / 57 A pk | 2.4 / 11 A pk | C. **Amplitudes**, not rms (the SPEC 5.1 bound treated them as amplitudes too) |
| Kt at peak / linear Kt | 0.84 | 0.90 | 0.82 | 0.75 | I: vendor peak torque ÷ (Kt × peak A rms). Peers at peak: DAMIAO J10010L 0.74, ENCOS EC-A8116 0.81 (P) |
| R_th winding–ambient, one node (K/W) | 2.5 (1.65–3.5) | 1.6 (0.93–2.8) | 3.2 (2.3–4.7) | 7.5 (4–12) | I: low = RobStride's plate rating; nominal / high = no plate, scaled from ENCOS EC-A8116 and MyActuator X8/X10/X6/X4 temperature-rise tables by housing area |
| τ_th, one node (s) | 300 (140–1200) | 400 (110–1250) | 250 (110–550) | 150 (75–500) | I, same sources |
| Trip temperature (°C) | 145 | 145 | 135 (manual says 145 and 135) | 135 | C, EN manuals. No derating point is published: derate from 120 °C (Prop) |
| Standby | ≤ 1.9 W | ≤ 1.9 W | ≤ 0.86 W | ≤ 0.86 W | C (≤ 40 / 18 mA at 48 V) |

Model, per motor and every physics step:
- phase current from torque with the Kt saturation above rated current (`tau = Kt I − k (I − I_r)²`, k puts the
  vendor peak torque at the vendor peak current);
- copper loss `3 R(T) I²` with R rising 0.393 %/K; drag `I_no-load × Kt × |ω|`;
- bus power = mechanical power through the gear (0.92, I) and driver (0.97, I) efficiencies, plus losses, actuator
  standby and a 30 W electronics load (U: motion computer, IMUs, camera; not in the research). Braking returns power;
- winding temperature, first-order (owner decision; logged as `motor_temp`, drives the derating), and a two-node
  winding / housing model fitted to RobStride's own overload table (`motor_temp_burst`). The two-node model with
  the plate value of R_th reproduces that table within a factor 2 at the high-torque rows (RS03 60 N·m: 13 s vendor,
  15–18 s model). The first-order model cannot match both the 13 s and the 393 s rows; with the nominal
  (no-plate) values it trips earlier than the vendor at low torque, which is the conservative side. Short bursts
  (sprint, push recovery) are judged on the two-node value; long duty (endurance) on the first-order value.
- `MotorBank(..., band="worst")` runs the high-R, high-R_th, low-τ corner for sensitivity checks.
- **Metrics** (`metrics.py`) read only the log:
  - torso tilt from vertical, plate angle, push force;
  - pelvis height along −g, foot slip;
  - first failure: tilt > 20°, pelvis drop > 0.10 m, a sole moving > 20 mm, or a foot unloaded for > 50 ms;
  - the value held for `hold_s` before failure;
  - torque demand windows.
- **Scorecard** (`machine/scorecard.py`): each test records status, metrics, criteria, trial count and per-metric
  n / mean / worst / variance. Trial 1 is nominal; later trials sample friction 0.7–0.9 and mass ×0.97–1.03.

## Tier 0 in simulation (`tier0.py`)

| Test | What the sim does | Pass marks |
|---|---|---|
| T0.1 Mass | MJCF mass, zero-pose COM and limb masses vs the description roll-up; height; standing COM height after settling | ≤ 31 kg (O), generator checks (Prop), height ±10 mm |
| T0.2 Joints | Fixed base, gravity on, each joint alone through its range on a minimum-jerk profile (≤ 3 rad/s, ≤ 8 rad/s²) under PD + gravity compensation. Effort and speed margins at 44.4 / 36 V | every limit reached ±2°, actuator peak ≥ URDF effort, no saturation |
| T0.4 Tilt | Stand, then tilt the plate at 1.5°/s (toes up / down, left / right side up) until a failure | worst ≥ 10° (Prop); standing RMS torque ≤ 0.7 × rated (SPEC 6 Prop) |
| T0.5 Push | Stand, then push at the chest at 2 N/s from front / back / left / right until a failure | worst ≥ 25 N (Prop); bus current ≤ SPEC 5.1 design value |

The scorecard also gives, for every motor group, the maximum torque demand while standing, during the tilts and
during the pushes (before failure). Each 60 N·m group is compared with both RS03 (60 / 20.5 N·m) and RS04
(120 / 37.5 N·m), whatever the variant.

## Known gaps

- The tilt and push limits come from the simple stand controller. A controller that uses the ankles, hips and
  arms better will hold more.
- Collision geometry is crude, so ranges are not checked for self-collision.
- No pack model: there is no voltage sag and no regen clamp (bus runs are repeated at 44.4 V and 36 V instead).
- The thermal parameters are estimates from peer motors until the SPEC Open Q14 bench test exists.
- The ankle linkage is a linear map, not the RSU closed loop.
