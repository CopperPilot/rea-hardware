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

The walking controllers (MPC + whole-body QP, and the RL policy) are **not** started. They implement the same
protocol and are scored on the same scenarios.

## Scenarios, log and metrics

- **Scenarios** (`data/scenarios/t0_*.yaml`, `machine/scenario.py`) describe what is done and how it is judged,
  never how a backend does it: params, trials, randomisation ranges, and criteria tagged C / O / Prop.
  T0.3, T0.6, T0.7 and T0.8 are `status: stub` with `needs:` (walking controller, power models, hardware).
- **Log** (`log.py`, `machine/runlog.py`): one `.npz` per run.
  - Channels: joint q / q̇ / demand / delivered torque; motor demand / delivered / velocity / phase current;
    base pose and twist; COM; foot forces and positions; CoP; gravity (plate tilt); external force; bus
    voltage / current / power.
  - In sim the bus is a fixed voltage source and power is Σ τω. Copper loss is not modelled because the RobStride
    phase resistance is unpublished (SPEC Open Q15), so the logged bus power is a lower bound.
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
- No pack model: there is no voltage sag and no regen clamp, and copper loss is not modelled.
- No thermal model: the 70 %-of-rated rule from SPEC 6 is the only thermal check.
- The ankle linkage is a linear map, not the RSU closed loop.
