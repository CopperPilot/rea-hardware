"""Tier 0 inspection gates in simulation: T0.1 mass, T0.2 joint range / torque, T0.4 tilt, T0.5 static push.
T0.3 runs with the MPC walking controller (robot/tier1.py t03_estop); T0.6-T0.8 are stub scenarios (they need
power models or hardware).

Every runnable scenario returns a machine.scorecard.TestResult. Its metrics are computed from run logs
(robot/metrics.py) or, for T0.1 / T0.2 capability checks, from the model. Repeated trials randomise friction and
mass within the scenario's ``randomize`` ranges (trial 1 nominal) and report n / mean / worst / variance.

    from rea_hardware.robot.tier0 import run_tier0
    card = run_tier0("rs03", out="build/robot")
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..machine.scenario import Scenario, load_dir
from ..machine.scorecard import Criterion, Scorecard, TestResult, TrialStats
from . import metrics as RM
from .controller import JointCommand, RobotState
from .description import DATA, RobotDescription, load
from .mjcf import FLOOR_FRICTION, build_mjcf

SCENARIOS = DATA / "scenarios"
DIRS_TILT = {"toes_up": (1, 0), "toes_down": (-1, 0), "left_up": (0, 1), "right_up": (0, -1)}
DIRS_PUSH = {"front": (-1, 0), "back": (1, 0), "left": (0, -1), "right": (0, 1)}  # side the push comes FROM
RS = {"RS03": (60.0, 20.5), "RS04": (120.0, 37.5)}  # peak / rated mid, [A] 1.1 (C)


@dataclass
class Options:
    trials: int | None = None  # override every scenario's trial count
    quick: bool = False  # 4x faster ramps, 1 trial (smoke runs, tests)
    directions: list[str] | None = None  # restrict tilt / push directions
    joints: list[str] | None = None  # restrict the T0.2 sweep
    seed: int = 1
    save_logs: Path | None = None  # write the trial-1 run logs (.npz) here
    log: Callable[[str], None] = print
    demand: dict = field(default_factory=dict)  # filled by the runners: phase -> list of demand dicts


# ------------------------------------------------------------------------------------------------ helpers
def _evaluate(sc: Scenario, metrics: dict, overrides: dict | None = None) -> list[dict]:
    out = []
    for c in sc.criteria:
        if overrides and c.metric in overrides:
            c = Criterion(c.metric, c.op, overrides[c.metric], c.tag, c.note)
        out.append(c.evaluate(metrics))
    return out


def _trial_params(sc: Scenario, trial: int, seed: int) -> tuple[float, float]:
    """(friction, mass_scale): trial 0 nominal, later trials sampled uniformly from ``randomize``."""
    rnd = sc.params.get("randomize", {})
    if trial == 0 or not rnd:
        return FLOOR_FRICTION[0], 1.0
    rng = np.random.default_rng(seed * 1000 + trial)
    mu = float(rng.uniform(*rnd.get("friction", [FLOOR_FRICTION[0]] * 2)))
    ms = float(rng.uniform(*rnd.get("mass_scale", [1.0, 1.0])))
    return mu, ms


def _n_trials(sc: Scenario, opt: Options) -> int:
    if opt.trials is not None:
        return opt.trials
    return 1 if opt.quick else sc.trials


def _abort(st: RobotState) -> bool:
    """Obvious fall: stop simulating (the metrics still come from the log)."""
    zb = np.array(RM.quat_z_axis(st.base_quat[None])[0])
    up = -st.gravity / np.linalg.norm(st.gravity)
    return float(zb @ up) < math.cos(math.radians(45)) or st.base_pos[2] < 0.35


# ------------------------------------------------------------------------------------------------ T0.1
def t01_mass(desc: RobotDescription, sc: Scenario, opt: Options) -> TestResult:
    from .sim import MujocoRobot, SimConfig, run
    from .stand import StandController

    mj = __import__("mujoco")
    m = mj.MjModel.from_xml_string(build_mjcf(desc, floating=True))
    d = mj.MjData(m)
    mj.mj_forward(m, d)
    roll = desc.mass_rollup()
    model_mass = float(m.body_subtreemass[0])
    pelvis = mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, "pelvis")
    com_model = d.subtree_com[pelvis]
    com_desc = np.asarray(roll["com_mm"]) * 1e-3
    limb_err = []
    limbs_model: dict[str, float] = {}  # per-limb masses from the compiled bodies
    for lk in desc.links:
        bid = mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, lk.name)
        k = desc.limb_of(lk.name)
        limbs_model[k] = limbs_model.get(k, 0.0) + float(m.body_mass[bid])
    for k, v in roll["limbs"].items():
        limb_err.append(abs(limbs_model[k] - v) / v * 100.0)
    # zero-pose height: head top above the sole
    p = desc.params
    height = p["pelvis_height_m"] + p["head_yaw_z_m"] + p["head_top_m"]
    # standing COM height after settling under the stand controller
    robot = MujocoRobot(desc, SimConfig())
    robot.reset(robot.pose_vector(desc.poses["stand"]))
    lg = run(robot, StandController(desc), sc.params.get("stand_settle_s", 1.0), meta={"scenario": sc.id})
    com_h = float(lg["com"][-1, 2] - np.mean(lg["foot_pos"][-1, [2, 5]]))
    metrics = {
        "mass_kg": round(roll["total_kg"], 3), "mass_low_kg": roll["range_kg"][0], "mass_high_kg": roll["range_kg"][1],
        "model_mass_kg": round(model_mass, 4),
        "model_mass_err_pct": round(abs(model_mass - roll["total_kg"]) / roll["total_kg"] * 100, 4),
        "model_com_err_mm": round(float(np.linalg.norm(com_model - com_desc)) * 1e3, 3),
        "limb_mass_err_pct_max": round(max(limb_err), 4),
        "height_mm": round(height * 1e3, 1), "height_err_mm": round(abs(height - desc.targets["height_m"]) * 1e3, 1),
        "standing_com_height_mm": round(com_h * 1e3, 1),
        "zero_pose_com_mm": np.round(com_model * 1e3, 1).tolist(),
        "limbs_kg": {k: round(v, 3) for k, v in limbs_model.items()},
        "subsystems_kg": {s["subsystem"]: s["kg"] for s in roll["subsystems"]},
        "actuators": desc.actuator_counts(),
    }
    crit = _evaluate(sc, metrics)
    notes = [f"budget range {roll['range_kg'][0]:.1f}-{roll['range_kg'][1]:.1f} kg (SPEC 4); the <= 31 kg mark is "
             f"checked on the nominal budget. High end {'misses' if roll['range_kg'][1] > 31 else 'meets'} 31 kg."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, notes=notes)


# ------------------------------------------------------------------------------------------------ T0.2
class _SweepController:
    """Fixed-base PD + gravity compensation; one joint follows a 0 -> lower -> upper -> 0 profile."""

    name = "sweep-pd-gravity"

    def __init__(self, desc: RobotDescription, base_height: float):
        mj = __import__("mujoco")
        self.mj = mj
        self.m = mj.MjModel.from_xml_string(build_mjcf(desc, floating=False, base_height=base_height))
        self.d = mj.MjData(self.m)
        jid = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_JOINT, j.name) for j in desc.joints]
        self.qadr = np.array([self.m.jnt_qposadr[i] for i in jid])
        self.dadr = np.array([self.m.jnt_dofadr[i] for i in jid])
        self.kp = np.array([max(desc.gains[j.group][0], 100.0) for j in desc.joints])
        self.kd = np.array([max(desc.gains[j.group][1], 3.0) for j in desc.joints])
        self.n = len(desc.joints)
        self.profile: Callable[[float], tuple[float, float]] | None = None
        self.idx = 0

    def reset(self, state, params):
        pass

    def __call__(self, s: RobotState) -> JointCommand:
        self.d.qpos[self.qadr] = s.q
        self.d.qvel[self.dadr] = s.qd
        self.mj.mj_forward(self.m, self.d)
        q_des, qd_des = np.zeros(self.n), np.zeros(self.n)
        if self.profile is not None:
            q_des[self.idx], qd_des[self.idx] = self.profile(s.t)
        return JointCommand(q_des, qd_des, self.kp, self.kd, self.d.qfrc_bias[self.dadr].copy())


def _profile(lo: float, hi: float, v: float, hold: float, acc: float = 8.0):
    """0 -> lo -> hold -> hi -> hold -> 0, minimum-jerk segments with peak speed <= v and peak acceleration <= acc
    (no velocity steps, so the PD damping term does not spike at the corners, and inertial torque stays small);
    returns (f(t) -> (q, qd), duration)."""
    pts = [(0.0, 0.0)]
    t = 0.0
    for a, b in ((0.0, lo), (lo, lo), (lo, hi), (hi, hi), (hi, 0.0)):
        # min-jerk: peak speed 1.875 d / T, peak acceleration 5.77 d / T^2
        t += max(1.875 * abs(b - a) / v, math.sqrt(5.774 * abs(b - a) / acc)) if a != b else hold
        pts.append((t, b))
    ts = np.array([p[0] for p in pts])
    qs = np.array([p[1] for p in pts])

    def f(tt: float):
        if tt >= ts[-1]:
            return 0.0, 0.0
        k = int(np.searchsorted(ts, tt, side="right")) - 1
        T = ts[k + 1] - ts[k]
        if T <= 0 or qs[k + 1] == qs[k]:
            return float(qs[k]), 0.0
        s = (tt - ts[k]) / T
        dq = qs[k + 1] - qs[k]
        return (float(qs[k] + dq * (10 * s**3 - 15 * s**4 + 6 * s**5)),
                float(dq * (30 * s**2 - 60 * s**3 + 30 * s**4) / T))

    return f, float(ts[-1])


def t02_joints(desc: RobotDescription, sc: Scenario, opt: Options) -> TestResult:
    from .sim import MujocoRobot, SimConfig, run

    P = sc.params
    v = P["sweep_speed_rad_s"]
    acc = P.get("sweep_accel_rad_s2", 8.0)
    hold = P["end_hold_s"]
    tol = P["range_tol_deg"]
    bh = P["base_height_m"]
    cfg = SimConfig(floating=False, base_height=bh, record_every=2)
    robot = MujocoRobot(desc, cfg)
    ctrl = _SweepController(desc, bh)
    anc = desc.ankle_capability()
    vn, ve = desc.bus["nominal_v"], desc.bus["empty_v"]
    rows, shorts, sat_max = [], [], 0.0
    for i, j in enumerate(desc.joints):
        a = desc.actuator_for(j)
        if a is None:
            key = "pitch" if j.group == "ankle_pitch" else "roll"
            peak = anc[f"{key}_peak_nm"]
            w_nom, w_emp = anc[f"{key}_no_load_rad_s_nominal"], anc[f"{key}_no_load_rad_s_empty"]
            act = "2 x RS06 (linkage)"
        else:
            peak, w_nom, w_emp, act = a.peak_torque, a.no_load_speed(vn), a.no_load_speed(ve), a.name
        row = {"joint": j.name, "index": j.index, "actuator": act, "range_deg": list(j.range_deg),
               "urdf_effort_nm": j.effort, "peak_nm": round(peak, 2), "effort_margin": round(peak / j.effort, 3),
               "urdf_vel_rad_s": j.velocity, "no_load_rad_s_nominal": round(w_nom, 2),
               "no_load_rad_s_empty": round(w_emp, 2), "speed_margin_nominal": round(w_nom / j.velocity, 3),
               "speed_margin_empty": round(w_emp / j.velocity, 3)}
        if a is not None:
            row["torque_at_urdf_vel_nominal_nm"] = round(a.torque_limit(j.velocity, vn), 2)
            row["torque_at_urdf_vel_empty_nm"] = round(a.torque_limit(j.velocity, ve), 2)
        if opt.joints is None or j.name in opt.joints:
            lo, hi = j.range
            f, dur = _profile(lo, hi, v, hold, acc)
            ctrl.profile, ctrl.idx = f, i
            robot.reset(np.zeros(len(desc.joints)), on_floor=False)
            lg = run(robot, ctrl, dur + 0.3, meta={"scenario": sc.id, "joint": j.name})
            q = lg["q"][:, i]
            short_lo = max(0.0, math.degrees(q.min() - lo))
            short_hi = max(0.0, math.degrees(hi - q.max()))
            dm = RM.demand(lg)
            sat = float(dm["motor_sat_frac"].max())
            sat_max = max(sat_max, sat)
            shorts.append(max(short_lo, short_hi))
            row.update({"reached_deg": [round(math.degrees(q.min()), 2), round(math.degrees(q.max()), 2)],
                        "short_deg": round(max(short_lo, short_hi), 3),
                        "sweep_demand_max_nm": round(float(dm["joint_max"][i]), 2), "sweep_saturation_frac": round(sat, 4)})
        rows.append(row)
    # ankle crank angles needed (equivalent linear map): pitch-only, roll-only and the corner case
    B = desc.ankle_matrix()
    pj, rj = desc.joint("left_ankle_pitch"), desc.joint("left_ankle_roll")
    corners = [B.T @ np.array([p_, r_]) for p_ in pj.range for r_ in rj.range]
    crank = np.degrees(np.array(corners))
    metrics = {
        "range_short_deg_max": round(max(shorts), 3) if shorts else None,
        "effort_margin_min": min(r["effort_margin"] for r in rows),
        "sweep_saturation_frac_max": round(sat_max, 4),
        "speed_margin_nominal_min": min(r["speed_margin_nominal"] for r in rows),
        "speed_margin_empty_min": min(r["speed_margin_empty"] for r in rows),
        "ankle_crank_deg_range": [round(float(crank.min()), 1), round(float(crank.max()), 1)],
        "ankle_crank_limit_deg": desc.ankle["crank_range_deg"],
        "joints": rows, "joints_swept": len(shorts),
    }
    crit = _evaluate(sc, metrics, {"range_short_deg_max": tol})  # the scenario tolerance sets the pass mark
    notes = ["Self-collision is not modelled (primitive geometry, no CAD); ranges are the SPEC values.",
             "Holding rated torque for a pulse is a static-rig (hardware) test; the sim checks the envelope.",
             f"Speed margins at {vn} V / {ve} V use no-load speed scaled with voltage (I); joints below 1.0 at the "
             "empty bus are SPEC finding 2 (Open Q2).",
             f"Ankle crank angle needed at the pitch x roll corners: {metrics['ankle_crank_deg_range']} deg vs the "
             f"R1 crank envelope {desc.ankle['crank_range_deg']} (linear map, Open Q8)."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, notes=notes)


# ------------------------------------------------------------------------------------------------ T0.4 / T0.5
def _ramp_run(desc: RobotDescription, sc: Scenario, opt: Options, kind: str, direction: str, trial: int):
    """One tilt or push ramp; returns (held value, failure dict, standing demand, pre-failure demand, log)."""
    from .sim import MujocoRobot, SimConfig, run, tilted_gravity
    from .stand import StandController

    P = sc.params
    mu, ms = _trial_params(sc, trial, opt.seed)
    robot = MujocoRobot(desc, SimConfig(friction=(mu, FLOOR_FRICTION[1], FLOOR_FRICTION[2])), mass_scale=ms)
    robot.reset(robot.pose_vector(desc.poses["stand"]))
    settle = P["settle_s"]
    speed = 4.0 if opt.quick else 1.0
    if kind == "tilt":
        rate, top = P["rate_deg_s"] * speed, P["max_deg"]
        sx, sy = DIRS_TILT[direction]

        def hook(t, rob):
            a = min(top, rate * max(0.0, t - settle))
            rob.set_gravity(tilted_gravity(sx * a, sy * a))
    else:
        rate, top = P["rate_n_s"] * speed, P["max_n"]
        sx, sy = DIRS_PUSH[direction]
        robot.set_push(np.zeros(3), np.asarray(P["push_point_torso_m"], float))

        def hook(t, rob):
            f = min(top, rate * max(0.0, t - settle))
            rob.set_push(np.array([sx * f, sy * f, 0.0]))

    dur = settle + top / rate + 1.0
    lg = run(robot, StandController(desc), dur, hook=hook, abort=_abort,
             meta={"scenario": sc.id, "direction": direction, "trial": trial + 1, "friction": mu, "mass_scale": ms})
    t_check = min(0.5, settle)
    fail = RM.first_failure(lg, t_start=t_check, **P["failure"])
    series = RM.platform_tilt_deg(lg) if kind == "tilt" else RM.push_force_n(lg)
    held = RM.value_held(lg, series, fail["t"], P["hold_s"])
    stand = RM.demand(lg, t_check, settle)
    pre = RM.demand(lg, t_check, (fail["t"] - P["hold_s"]) if fail["t"] else None)
    if opt.save_logs is not None and trial == 0:
        lg.save(Path(opt.save_logs) / f"{sc.id.replace('.', '_')}_{direction}_{desc.variant}.npz")
    return held, fail, stand, pre, (mu, ms)


def _ramp_test(desc: RobotDescription, sc: Scenario, opt: Options, kind: str) -> TestResult:
    dirs = [d for d in sc.params["directions"] if opt.directions is None or d in opt.directions]
    if not dirs:
        return TestResult(sc.id, sc.name, sc.tier, "MISSING", trial_count=0,
                          notes=[f"no {kind} direction selected (options.directions = {opt.directions})"])
    n = _n_trials(sc, opt)
    unit = "deg" if kind == "tilt" else "n"
    per_dir: dict[str, list[float]] = {d: [] for d in dirs}
    reasons: dict[str, list[str]] = {d: [] for d in dirs}
    stand_rms, trials_meta = [], []
    t0 = time.time()
    for trial in range(n):
        for dname in dirs:
            held, fail, stand, pre, (mu, ms) = _ramp_run(desc, sc, opt, kind, dname, trial)
            per_dir[dname].append(held)
            reasons[dname].append(fail["reason"] or "reached ramp end")
            opt.demand.setdefault("standing", []).append(stand)
            opt.demand.setdefault(kind, []).append(pre)
            stand_rms.append(stand["motor_rms"])
            trials_meta.append({"trial": trial + 1, "direction": dname, "friction": round(mu, 3),
                                "mass_scale": round(ms, 4), f"held_{unit}": round(held, 2), "failure": fail})
            opt.log(f"  {sc.id} {dname:9s} trial {trial + 1}/{n}: {held:6.1f} {unit} ({fail['reason'] or 'ramp end'})")
    key = "tilt" if kind == "tilt" else "push"
    metrics: dict = {}
    stats = {}
    for dname, vals in per_dir.items():
        st = TrialStats.of(vals)
        stats[f"{key}_{dname}_{unit}"] = st.as_dict()
        metrics[f"{key}_{dname}_{unit}"] = round(st.worst, 2)
    worst_all = min(metrics.values()) if metrics else float("nan")
    metrics[f"min_{key}_{unit}"] = round(worst_all, 2)
    stats[f"min_{key}_{unit}"] = TrialStats.of([min(per_dir[d][k] for d in dirs) for k in range(n)]).as_dict()
    metrics["failure_modes"] = {d: sorted(set(r)) for d, r in reasons.items()}
    overrides = {}
    if kind == "tilt":
        rated = np.array([desc.actuators[m.actuator].rated_torque for m in desc.motors])
        frac = desc.raw["actuators"].get("thermal_rated_fraction", 0.7)
        metrics["stand_thermal_ratio_max"] = round(float(np.max(np.max(stand_rms, axis=0) / (frac * rated))), 4)
    else:
        cur = [d["bus_current_max_a"] for d in opt.demand.get("push", [])]
        metrics["bus_current_max_a"] = round(max(cur), 2) if cur else None
        design = sc.params.get("bus_current_design_a", {}).get(desc.variant)
        if design:
            overrides["bus_current_max_a"] = design
    metrics["trials"] = trials_meta
    crit = _evaluate(sc, metrics, overrides)
    notes = [f"stand controller: robot/stand.py (quasi-static, no stepping); ramp {'x4 (quick)' if opt.quick else 'as specified'}",
             f"wall time {time.time() - t0:.0f} s"]
    notes.append("friction / mass randomised after trial 1 (Prop ranges)")
    if kind == "tilt":
        notes.append("plate tilt = rotated gravity vector.")
    else:
        notes.append("bus current = (mechanical power through gear / driver efficiency + copper loss + drag + standby "
                     "+ electronics) / bus voltage (machine/actuator.py MotorBank, estimated parameters). A static "
                     "push draws little power; the SPEC 5.1 check that matters is the dynamic one (Tier 1 card).")
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


def t04_tilt(desc, sc, opt):
    return _ramp_test(desc, sc, opt, "tilt")


def t05_push(desc, sc, opt):
    return _ramp_test(desc, sc, opt, "push")


def t03_estop(desc, sc, opt):
    """T0.3 with the MPC + whole-body QP walking controller (the walking condition needs one); the Tier 1 card of
    each controller repeats it with that controller (robot/tier1.py)."""
    from . import tier1

    o = tier1.Options(trials=opt.trials, quick=opt.quick, seed=opt.seed, log=opt.log, save_logs=opt.save_logs)
    return tier1.t03_estop("mpc", desc, sc, o)


RUNNERS = {"mass_properties": t01_mass, "joint_sweep": t02_joints, "estop": t03_estop, "tilt": t04_tilt,
           "push": t05_push}


# ------------------------------------------------------------------------------------------------ torque report
def torque_report(desc: RobotDescription, demand: dict) -> list[dict]:
    """Max torque demand per motor group and phase vs the fitted actuator and vs RS03 / RS04."""
    groups: dict[str, list[int]] = {}
    for k, mo in enumerate(desc.motors):
        groups.setdefault(mo.group, []).append(k)
    rows = []
    for g, idx in groups.items():
        mo = desc.motors[idx[0]]
        a = desc.actuators[mo.actuator]
        row = {"group": g, "motors": len(idx), "actuator": mo.actuator, "peak_nm": a.peak_torque,
               "rated_nm": a.rated_torque}
        for phase in ("standing", "tilt", "push"):
            ds = demand.get(phase, [])
            if ds:
                row[f"{phase}_max_nm"] = round(float(max(np.max(d["motor_max"][idx]) for d in ds)), 2)
        ds = demand.get("standing", [])
        if ds:
            row["standing_rms_nm"] = round(float(max(np.max(d["motor_rms"][idx]) for d in ds)), 2)
        worst = max(row.get(f"{p}_max_nm", 0.0) for p in ("standing", "tilt", "push"))
        row["worst_max_nm"] = worst
        row["worst_vs_peak"] = round(worst / a.peak_torque, 3)
        if g not in ("ankle_motor", "shoulder_yaw", "elbow", "wrist_roll", "head_pitch", "head_yaw"):
            for name, (pk, rt) in RS.items():
                row[f"vs_{name}_peak"] = round(worst / pk, 3)
                if "standing_rms_nm" in row:
                    row[f"standing_vs_{name}_rated"] = round(row["standing_rms_nm"] / rt, 3)
        rows.append(row)
    return rows


# ------------------------------------------------------------------------------------------------ driver
def run_tier0(variant: str = "rs03", out: Path | str | None = "build/robot", options: Options | None = None,
              description: Path | str | None = None) -> Scorecard:
    opt = options or Options()
    desc = load(description, variant=variant)
    scen = load_dir(SCENARIOS, tier=0)
    card = Scorecard(f"humanoid-oss Tier 0 (simulation), variant {variant}",
                     meta={"robot": desc.name, "variant": variant, "variant_label": desc.raw["variants"][variant]["label"],
                           "spec": desc.raw["spec"], "bus_v": desc.bus["nominal_v"], "simulator": "mujoco",
                           "quick": opt.quick, "mass_kg": round(desc.total_mass(), 3),
                           "joints": len(desc.joints), "motors": len(desc.motors),
                           "actuators": desc.actuator_counts()})
    t0 = time.time()
    for sc in scen:
        if not sc.runnable:
            card.add(TestResult(sc.id, sc.name, sc.tier, "STUB", needs=list(sc.needs), trial_count=0,
                                notes=[" ".join(sc.description.split())]))
            continue
        opt.log(f"{sc.id} {sc.name} ...")
        r = RUNNERS[sc.kind](desc, sc, opt)
        card.add(r)
        opt.log(f"{sc.id} {sc.name}: {r.status}")
    card.meta["torque_demand"] = torque_report(desc, opt.demand)
    card.meta["wall_s"] = round(time.time() - t0, 1)
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"humanoid_oss_{variant}.xml").write_text(build_mjcf(desc))
        card.write_json(out / "scorecard.json")
        (out / "scorecard.md").write_text(markdown(card))
    return card


def markdown(card: Scorecard) -> str:
    m = card.meta
    lines = [f"# {card.title}", "",
             f"{m['variant_label']}. Mass {m['mass_kg']} kg, {m['joints']} joints, {m['motors']} motors "
             f"({', '.join(f'{v} {k}' for k, v in m['actuators'].items())}). Bus {m['bus_v']} V. "
             f"Overall: **{'PASS' if card.passed else 'FAIL'}** "
             f"({', '.join(f'{v} {k}' for k, v in card.counts().items() if v)}).", "",
             card.markdown_table(), ""]
    td = m.get("torque_demand") or []
    if td:
        lines += ["## Torque demand per motor group (max over trials, before failure)", "",
                  "| Group | Motors | Actuator | Standing max / RMS | Tilt max | Push max | vs peak | vs RS03 60 | vs RS04 120 | standing RMS vs RS03 / RS04 rated |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for r in td:
            lines.append(
                f"| {r['group']} | {r['motors']} | {r['actuator']} | {r.get('standing_max_nm', '-')} / "
                f"{r.get('standing_rms_nm', '-')} | {r.get('tilt_max_nm', '-')} | {r.get('push_max_nm', '-')} | "
                f"{r['worst_vs_peak']} | {r.get('vs_RS03_peak', '-')} | {r.get('vs_RS04_peak', '-')} | "
                f"{r.get('standing_vs_RS03_rated', '-')} / {r.get('standing_vs_RS04_rated', '-')} |")
        lines.append("")
    for r in card.results:
        if r.notes:
            lines.append(f"**{r.id} {r.name}.** " + " ".join(r.notes))
            lines.append("")
    lines.append("Pass marks tagged Prop are proposals (SPEC 10), not owner-accepted requirements.")
    return "\n".join(lines) + "\n"
