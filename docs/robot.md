# humanoid-oss in rea-hardware (`src/rea_hardware/robot/`)

The humanoid capability: the robot model from the humanoid-oss SPEC, a
MuJoCo simulation with actuator envelopes, one scenario and log format for sim and hardware, and the Tier 0 gates
in simulation, an actuator electro-thermal model, two walking controllers (MPC + whole-body QP, and an RL policy)
and the Tier 1 events per controller. It builds on the shared machine core (`docs/machine-core.md`).

```
pip install -e '.[robot]'          # mujoco, quadprog   (+ '.[robot-rl]' for RL training: jax, mujoco-mjx, brax)
rea-hw robot tier0 [--variant rs03|rs04] [--trials N] [--quick] [--logs]   -> build/robot/scorecard.json + .md
rea-hw robot mjcf  [--variant rs03|rs04] [--out FILE] [--fixed-base]       -> the generated MJCF
rea-hw robot tier1 --controller mpc|rl [--variant rs03|rs04]               -> build/robot/<controller>/scorecard.json + .md
rea-hw robot compare                                                       -> build/robot/comparison.md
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
- **What it does** (sim, rs03 card): stands, starts, walks and stops. Highest speed held over the 20 m sprint
  1.13 m/s at 44.4 V and 0.93 m/s at 36 V (1.30 m/s with the rs04 variant); every 1.5–2.5 m/s sprint falls after
  1.3–1.6 m/s peaks. It turns in place, but 0.5 m/s circle laps mostly fall or under-turn (yaw tracking ~70 %),
  so T1.3 fails. Pushes while walking at 1.0 m/s: 18.8 N·s front, 22.5 back, only 3.75 N·s from either side.
  The failure mode is lateral: the 72 mm foot leaves ±24 mm of ZMP room and crossing steps are not allowed, so a
  sideways push or a hard turn needs two steps it cannot plan in time.

### Controller A, rev 2: RS04 knees (`rs04k`)

**Why rev 1 fell with RS04 knees.** With the owner's rev 2 choice (RS04 at the knees, +0.56 kg per knee and twice
the knee rotor inertia), rev 1 walked 1.0 m/s for about 18 s, drifted sideways and then twisted and fell. The logs
(controller internals at 250 Hz, scripts in `/media/NG/rea-hardware/scratch/humanoid-rev2/mpc/`) show:

- **Yaw momentum of the swinging leg.** Each swing gives the robot ±1.0–1.3 N·m·s of yaw angular momentum
  (rs03: ±0.8). The arms were held at the default pose (posture weight 2), so the only thing that could cancel it
  was the stance foot: the stance hip yaw ran at up to 27 N·m and the 72 mm foot crept 0.2–0.5° in yaw every step.
  The swing foot also landed toed-in by a few degrees more each step (left −4.8° → −8°, right +4.8° → +8°), and
  rev 1 drew the first footstep's kinematic box in the stance foot's own frame, so the toe-in skewed long steps
  sideways by ~5 cm. Result: a slow lateral drift (0.3–0.8 m in 15 m), growing step-width asymmetry, then a stance
  foot that spun out (−155° in 0.15 s). rs03 has the same pattern with less momentum and stays on a stable cycle.
- **Pitch momentum of the swinging leg (measured, not the trigger).** The centre of pressure that the swing leg's
  angular momentum rate demands is up to ±0.2 m from the point-mass ZMP, twice the foot half-length. A multi-body
  ZMP term (the swing-leg momentum map A_leg J_leg⁻¹ times the planned foot acceleration, `GaitParams.k_limb`,
  `mpc.solve(zmp_offset=...)`) predicts it with correlation 0.93, but giving it to the planner made every walk
  *worse* (fell at 8–14 s): the plan then has to slosh the COM by ±3 m/s² every step and runs into the reach and
  step limits. It is kept in the code, off by default (k_limb = 0).
- **Speed and heading had no feedback.** Rev 1 walked 0.84–0.9 m/s on a 1.0 m/s command and the heading
  followed the feet.

**What changed (`walk_mpc.py`, `wbc.py`, `mpc.py`).**

| Change | Effect |
|---|---|
| Centroidal yaw-momentum damping task (`angmom_w = (0, 0, 20)`), arm / waist posture weight 2 → 0.2 | the arms and waist swing against the legs; rs04k walks with no foot spin-out (40 s → no fall, drift 5 cm) |
| Heading and path feedback: reference heading from ∫wz, reference point follows the robot along the path; PI on cross-track error, P on heading, slow integral on forward speed | straight walks stay within 0.05–0.15 m of the line over 300 m; speed 1.00 m/s on a 1.0 command |
| First footstep box in the heading frame; per-foot landing-yaw integral (`k_yaw_i`) | no toe-in growth (feet stay within ±2° of the heading) |
| Cubic (minimum RMS acceleration) swing path instead of minimum jerk; single support 0.45 s at 1.0 m/s, 0.34 s at 1.5 m/s (`t_ss_table`), double support 0.06 → 0.02 s; reach 0.28 → 0.33 m, step x up to 0.66 m | hip pitch RMS at 1.0 m/s 33 → 22 N·m (the swing hip accelerates the leg, and the stance hip cancels the reaction, so both scale with the swing acceleration) |
| Lateral step range 0.14–0.34 → 0.08–0.45 m | side push held while walking 1.0 m/s: 3.75 → 6 N·s (fails at 8–10 N·s) |
| Optional torsional friction limit in the QP (`yaw_r`), separate swing yaw / height weights | available; not needed with the yaw-momentum task, off by default |

Foot width: 95 mm instead of 72 mm made no measurable difference to the side push (same 8–10 N·s failure), so the
foot stays at 72 mm.

**What it does now (sim, battery model on).**

| Run | rs04k | rs03 | rs04 (reference) |
|---|---|---|---|
| 1.0 m/s straight, 5 min | walks 249 s (247 m at 1.00 m/s); falls when both **RS03 hip pitch** motors derate (134 °C); knees 76 °C | falls at 100 s on knee derate (130 °C), as rev 1 (96 s); drift ≤ 0.06 m | **300 s, no fall**: knees 84 °C, hips 56 °C, drift ≤ 0.05 m |
| 1.5 m/s straight | 1.53 m/s mean for 62.6 s, then falls on hip pitch derate (131 °C) | 65 s survived at 1.42 m/s (hip 120 °C, knee 117 °C) | – |
| Hip pitch RMS at 1.0 m/s | 21.9 N·m | 18.3 N·m | 21.5 N·m |

**The new limit is the RS03 hip pitch, not balance.** The heavier RS04 knee raises the swing leg's inertia about
the hip; at the same speed the hip pitch RMS is 23 % higher than with RS03 knees. For 5 min from 25 °C on the
first-order model the RS03 hip pitch must stay below about 18 N·m RMS; at 1.0 m/s it needs 22. Options: RS04 at the
hip pitch too (the `rs04` variant walks the full 5 min), a straighter-legged gait (planned for later), or walking
at ≤ 0.9 m/s.

### Controller B: RL policy trained in MJX (`rl/env.py`, `rl/train.py`, `rl/policy.py`)

- **Env** (`pip install -e '.[robot,robot-rl]'`): the reduced training MJCF (only the feet collide), 4 ms
  physics steps, policy at 50 Hz. Each physics step runs the MIT PD law to the policy's leg targets
  (q_default + 0.5 a since rev 2; waist, arms and head hold the default pose), maps the ankles to motors A / B,
  clamps every motor to its torque–speed envelope at the episode's bus voltage and scales by the motor-strength
  factor. A test checks this map against `sim.py`.
- **Randomisation** (owner decision, unchanged in rev 2): floor friction 0.4–1.0; every body ×0.9–1.1 plus
  −1..+2 kg torso payload; motor strength ×0.85–1.10; latency 0–20 ms; bus 36–50.4 V; observation noise; velocity
  kicks up to 0.4 m/s every 5–10 s.
- **Commands (rev 2): a curriculum.** Each training environment keeps a level L in [0, 1] across its episodes.
  At L = 0 the commands are vx 0–0.5 m/s, no turning; at L = 1, vx −0.3..1.5 m/s, vy ±0.2 m/s, wz ±1.0 rad/s
  (10 % zero). At every command change L steps up 0.1 when the mean of exp(−|v_err|² / 0.1) over the last command
  was above 0.6, down 0.1 below 0.3, and down 0.05 on a fall.
- **Observations** (52, unchanged): gyro, gravity, estimated base velocity, command, leg joint angles / rates, last
  action, gait clock, per-foot contact.
- **Reward (rev 2, `env.REWARD`)**: no alive and no upright bonus. Velocity tracking exp(−|v_err|² / 0.25) and
  yaw-rate tracking exp(−wz_err² / 0.25); gait-clock foot height and foot-contact pattern; while the command is
  non-zero, single support with the swing foot up < 0.5 s, foot air time paid on touchdown (min(t_air, 0.4 s) −
  0.2 s), and a standing-still penalty (both feet down > 0.3 s); both feet in the air is penalised. Costs on tilt,
  torque, power, action rate, slip, hip roll / yaw posture, envelope saturation, falls.
- **Training**: brax PPO (entropy 5e-3), 4096 envs on one RTX 3060, about 40 k env steps/s on a free GPU.
  `rea-hw robot rl-train --restore state_<steps>.pkl` continues a run; `--level0` sets the starting curriculum
  level. Checkpoints and logs stay outside the repo (`/media/NG/rea-hardware/scratch/humanoid-rl/`). The packaged
  policies are `data/policies/rl_policy_<variant>.npz` + `.json` (full training config, the run history and the
  selected checkpoint); the runner takes the one for the robot's variant and falls back to rs03. They run with numpy
  only; the export check against brax's own inference gives max |Δa| = 5–7e-3.

**Rev 2: the policy walks.** Three runs, 136 min of GPU time in total (one RTX 3060):

| Run | Steps | Outcome |
|---|---|---|
| pilot, rs03 | 40.6 M from scratch, 20 min | steps from the first evaluation (2.5–2.9 touchdowns/s); in the CPU sim 0.69 m/s at a 1.0 m/s command. The curriculum barely moved (level 0.06): the level-up score exp(−e² / 0.04) was too strict, so it was widened to / 0.1 |
| main, rs03 | 151 M, continued from the pilot, 62 min | level 1.0 by about 70 M steps; holds 1.0 and 1.5 m/s. The 68 M checkpoint walked in circles (0.2–0.5 rad/s yaw drift on a straight command, in MJX too); the final one holds heading. Packaged as `rl_policy_rs03` |
| fine-tune, rs04k | 55 M, continued from main on the RS04-knee model, yaw-rate weight 1.0 → 2.5, level starting at 1.0, 54 min (GPU shared, slower) | packaged as `rl_policy_rs04k` |

Tier 1 (sim, rs04k), against controller A rev 2 (`humanoid-mpc-rev2`) on the same suite and variant:

| Event | RL rev 2 | MPC rev 2 | Pass mark |
|---|---|---|---|
| T0.3 E-stop | PASS (2 ms / 0.7 s) | PASS | ≤ 100 ms, ≤ 1 s |
| T1.1 Sprint | PASS. All trials hold 1.0 and 1.5 m/s (1.50–1.51 m/s, tilt 8°). At a 2.0 m/s command it overshoots to 2.7–2.8 m/s and 2 of 3 trials fall; 2.5 m/s all fall. The card's 2.72 m/s comes from the one 2.0 trial that finished, at 38° tilt; read 1.5 m/s as the stable speed | PASS, 1.83 m/s held; every top speed to 2.5 completes | ≥ 1.5 m/s |
| T1.3 Circle, figure-8 | PASS, figure-8 radial error 0.18 m RMS | PASS, 0.20 m | ≤ 0.25 m |
| T1.4 Endurance (extrap.) | FAIL, 0.14 h: an **RS06 ankle motor B** derates (first-order model); battery 0.88 h; knees 43–45 °C, hip pitch 38–45 °C | FAIL, 0.25 h: RS03 hip pitch derates; battery 0.84 h; knees 80 °C | ≥ 1 h |
| T1.5 Efficiency | PASS, CoT 1.07 at 1.5 m/s, idle 99 W | PASS, CoT 1.81, idle 83 W | CoT at ≥ 1.5 m/s |
| T1.7 Push while walking 1.0 m/s | PASS, 39 / 28 / 28 / 24 N·s front / back / left / right | FAIL, 9.4 / 20.6 / 5.6 / 7.5 N·s | ≥ 8 N·s |
| Peak bus current | 122 A (2.5 m/s sprint, falling), k_leg 0.11 | 71 A | design 232.5 A |

The RL rs03 card (`rl_policy_rs03` on rs03): T1.1 PASS 1.51 m/s, T1.3 FAIL (figure-8 error 0.61 m: it under-turns),
T1.4 FAIL 0.12 h (ankle B), T1.5 PASS CoT 1.17, T1.7 PASS 24 N·s minimum, peak bus 154 A.

What the RL gait does differently: it walks taller and with a lighter hip (hip pitch RMS 15.7 N·m in the dynamic
events against 43.6 for the MPC, knee 26.9 against 35.0) and loads the ankles instead (ankle motor RMS 10.4 against
5.9 N·m). That moves the thermal limit from the RS03 hip pitch (MPC) to the RS06 ankle motors (RL). Its lateral push
tolerance is 4× the MPC's. Known weaknesses: it does not stay inside the training range (2 m/s commands give 2.7 m/s
and falls; vx was trained only to 1.5 m/s), the feet slip more (2.3–2.6 m over the 20 m sprint against 1.4 for the
MPC). Next for B: train vx to 2.0–2.5 m/s, add an ankle-torque / ankle-power cost so the ankle motors do not set the
endurance limit, and a slip cost on the stance foot.

Rev 1 (four runs, 113 min of GPU time) did not walk:

| Run | Steps | Outcome |
|---|---|---|
| 1 | 33 M, stopped | the default pose was not passively stable (ankle kp 60 < m g h / 2 ≈ 100 N·m/rad); episodes ended at ~1.7 s with zero action. Gains raised (ankle 200, hip / knee 200) |
| 2 | 33 M, stopped | penalties (torque, power, roll / pitch rate) outweighed the tracking terms; the policy learned to end episodes early |
| 3 | 22 M, stopped | rebalanced, alive bonus; the exploration noise × kp 200 shook the robot (Σ τ² ≈ 11 000 per step) |
| 4 | 80 M, done | action scale 0.25, entropy 1e-3: survives 93–96 % of 20 s episodes with pushes and randomisation, but **stands still** in a balanced crouch for any command, in the MJX env and in the CPU sim alike (not a sim-to-sim gap) |

Run 4 found the standing optimum (alive + upright + partial foot-clock reward) and never left it. What it does
hold: on its own Tier 1 card it fails every walking event, by design of the gates (a lap or a duty cycle only
counts when the robot covers it, a push only counts when it was walking). Before those gates were added, the same
standing policy survived chest pushes of 28 / 26 / 15 / 17 N·s from front / back / left / right, about 4× the
lateral impulse the MPC survives while walking, at 110 W idle. Rev 2 (above) removed the alive bonus and added
the curriculum and the stepping terms.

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

T0.3 (e-stop) is now runnable and runs with the MPC controller in the Tier 0 card, and with each controller in
its Tier 1 card.

## Tier 1 in simulation (`tier1.py`)

```
rea-hw robot tier1 --controller mpc|rl [--variant rs03|rs04] [--trials N] [--quick] [--events T1.1,T1.7] [--logs]
        -> build/robot/<controller>[_<variant>]/scorecard.json + .md
rea-hw robot compare [cards ...]        -> build/robot/comparison.md (side by side + actuator sizing tables)
rea-hw robot rl-train [--steps 100e6]   -> trains controller B in MJX (robot-rl extra, GPU)
```

Each run is one MuJoCo simulation with the electro-thermal actuator model, executed in a process pool. Metrics
come from the logs. Trial 1 is nominal; later trials sample friction 0.7–0.9 and mass ×0.97–1.03. A fall is a
torso tilt above 50° or the pelvis below 0.38 m. The last 0.5 s before a fall is kept out of the demand
statistics: it is the fall, not the task.

| Test | What the sim does | Pass mark |
|---|---|---|
| T0.3 E-stop | Trigger at 3 s while standing, walking 1.0 m/s and holding 2 kg per hand. Drives switch to damping (kd = 4 × the stand kd: legs 20–24 N·m·s/rad) 2 ms later; contactor opens 0.5 s + 15 ms later; the bus bleeds with τ 0.3 s (U) | trigger→damping ≤ 100 ms, bus safe ≤ 1 s (Prop) |
| T1.1 Sprint | 20 m from standstill, command ramp 0.8 m/s², top speeds 1.0 / 1.5 / 2.0 / 2.5 m/s; trial 1 repeated at 36 V | highest stable speed ≥ 1.5 m/s (O) |
| T1.3 Circle, figure-8 | One lap each way at 0.5 m/s and 0.33 / 0.5 / 0.8 rad/s; figure-8 at 0.5 rad/s (R = 1 m). Radial error about the ideal circle | figure-8 completed, error RMS ≤ 0.25 m (Prop) |
| T1.4 Endurance | One 55 s duty cycle (stand, walk 1.0 m/s, turn, stop, pick up 1 kg per hand, carry at 0.5 m/s, stand), **extrapolated**: battery = 266 Wh × 0.9 / mean bus power; thermal = the cycle's torque / speed repeated through both winding models until a motor reaches 120 °C | runtime ≥ 1 h (Prop) |
| T1.5 Efficiency | Idle standing power, then CoT over the last 5 s of a 10 s walk at 1.0 and 1.5 m/s | CoT measured at ≥ 1.5 m/s (O) |
| T1.7 Disturbance | Walking 1.0 m/s, 0.1 s chest push from front / back / left / right, impulse by bisection (5 runs) in 0–60 N·s; survive = no fall for 3 s | worst ≥ 8 N·s (Prop) |

T1.2, T1.6, T1.8–T1.10 and T2.1–T2.7 are stubs; each lists what it needs.

The card's meta has the **actuator report**: per motor group, peak / RMS torque demand, peak / RMS speed,
saturation, peak temperatures, the share of samples outside the RS03 and RS04 envelopes at 44.4 V and 36 V, and
the peak bus current with the SPEC 5.1 simultaneity factor it implies. Read the peaks with care. The MPC's QP
keeps every motor inside the fitted actuator's envelope, so its peak demand is capped at that limit; the RMS and
the temperatures are the telling numbers. The RL policy's PD demand is not capped (the drive clamps it).

## RS03 or RS04 at the knees and hip pitch (SPEC Open Q1)

From the Tier 1 runs (cards in `build/robot/`, `rea-hw robot compare`). The demand comes from the controller that
walked in rev 1 (controller A). The rev 2 RL policy walks too, with a different load split (lighter hip pitch,
heavier ankles); see the controller B section.

**Torque and speed envelope.** In every dynamic event up to the speed the MPC holds (1.1–1.3 m/s), fewer than 1 % of
hip-pitch / knee samples sit outside the RS03 envelope at 44.4 V and at most 3–4 % at 36 V. Hip pitch and knee speed
demand grows about 8 rad/s per m/s of walking speed (8 rad/s at 0.93 m/s, 11 rad/s p99 at 1.35–1.45 m/s, peaks
15–19 rad/s in the steps before a fall). The RS03 delivers full torque only up to half its no-load speed
(knee_fraction 0.5, I): 9.7 rad/s at 44.4 V, 7.85 rad/s at 36 V. So the envelope starts to bind at about
1.2 m/s on a full bus and 0.95 m/s on an empty one (I, extrapolated from the trend), and no-load speed is reached
around 2.3 m/s (44.4 V) / 1.9 m/s (36 V). This matches the sprint: 1.13 m/s held at 44.4 V, 0.93 m/s at 36 V.
**RS04 has the same 200 rpm no-load speed, so it does not move this limit.** Only a faster ratio, a higher bus or a
straighter-legged gait does.

**Thermal (the binding constraint for RS03).** Controller A walks crouched (LIPM, COM 0.60–0.66 m). RMS torque in
the dynamic events: hip pitch 33.7 N·m and knee 29.0 N·m, i.e. 1.6× and 1.4× the RS03 rated 20.5 N·m (0.9× and
0.8× the RS04 rated 37.5 N·m). Repeating the 55 s duty cycle (knee RMS 23.8 N·m) through the winding models:

| Actuator at hip pitch + knee | First-order, nominal | First-order, worst corner | Two-node, nominal |
|---|---|---|---|
| RS03 | knee reaches 120 °C after 2.8 min | 0.9 min | 8.4 min |
| RS04 | steady 97 °C knee, 70 °C hip, never derates | derates after 2.8 min | steady 95 °C |

**Verdict.** RS03 does **not** suffice at the knees for sustained walking with this controller: it is torque-capable
(the QP stays inside the envelope) but overheats within minutes. RS04 at the knees runs at about 95 °C steady on the
nominal thermal estimate; hip pitch on RS03 stays at about 80 °C steady and passes. So: **RS04 at the knees, RS03 at
hip pitch** (SPEC Open Q1 option b, +1.1 kg), conditional on the thermal estimates (Open Q14 bench test) and on a
straighter-legged gait not removing the knee load. For speed, both run out at the same point: about 1.2 m/s (full
bus) / 0.95 m/s (empty) before the envelope binds, about 2.3 / 1.9 m/s at no-load.

**Peak bus current.** 89.5 A in the Tier 1 events with controller A (rs03), 85 A (rs04), always below 100 A; the
most negative (regen) value is about −20 A. That is k_leg ≈ 0.07 in the SPEC 5.1 formula against the assumed 0.30
(210 A). The simulated peaks are at walking speeds ≤ 1.4 m/s; jumps, falls arrested by the controller and running
are not in the suite, so keep the 210 A contactor / fuse design value until those exist, but size cells and bus
capacitance from 90–150 A short peaks (up to 149 A appears in the last half second before a fall, which the card excludes).

## Known gaps

- The tilt and push limits come from the simple stand controller. A controller that uses the ankles, hips and
  arms better will hold more.
- Collision geometry is crude, so ranges are not checked for self-collision.
- The 12S pack model (rev 2) has estimated resistance and OCV; no ageing or temperature dependence.
- The thermal parameters are estimates from peer motors until the SPEC Open Q14 bench test exists.
- The ankle linkage is a linear map, not the RSU closed loop.
