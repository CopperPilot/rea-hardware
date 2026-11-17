"""Tier 1 dynamic events (and T0.3 e-stop) in simulation, scored per controller on the same scenarios.

    from rea_hardware.robot.tier1 import run_tier1
    card = run_tier1("mpc", variant="rs03", out="build/robot/mpc")

Controllers: ``mpc`` (robot/walk_mpc.py: LIPM footstep MPC + whole-body QP) and ``rl`` (robot/rl/policy.py: PPO
policy trained in MJX). Both implement robot/controller.py and get the commanded velocity in
``state.extra['cmd_vel']``.

Every run is one MuJoCo simulation with the electro-thermal actuator model (robot/sim.py). Runs execute in a
process pool; each returns its run log and the metrics are computed from the logs only (robot/metrics.py). Trial 1
is nominal; later trials sample friction and mass from the scenario's ``randomize`` ranges.

The card's meta carries the actuator report (``actuator_report``): per motor group, peak / RMS torque and speed
demand in the dynamic events, envelope checks against RS03 and RS04 at 44.4 V and 36 V, peak temperatures, and the
peak bus current with the equivalent SPEC 5.1 simultaneity factor.
"""

from __future__ import annotations

import math
import multiprocessing as mp
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..machine.scenario import Scenario, load_dir
from ..machine.scorecard import Criterion, Scorecard, TestResult, TrialStats
from . import metrics as RM
from .description import DATA, RobotDescription, load
from .mjcf import FLOOR_FRICTION

SCENARIOS = DATA / "scenarios"
DIRS_PUSH = {"front": (-1.0, 0.0), "back": (1.0, 0.0), "left": (0.0, -1.0), "right": (0.0, 1.0)}  # side pushed FROM
SIXTY_NM_GROUPS = ("hip_pitch", "hip_roll", "hip_yaw", "knee", "waist_roll", "waist_yaw", "shoulder_pitch",
                   "shoulder_roll")
RS_CANDIDATES = ("RS03", "RS04")


@dataclass
class Options:
    trials: int | None = None
    quick: bool = False  # 1 trial, fewer speeds / rates / bisection steps (smoke runs, tests)
    seed: int = 1
    workers: int | None = None
    policy: str | None = None  # RL policy .npz (default: the packaged one)
    events: list[str] | None = None  # restrict to these scenario ids
    save_logs: Path | None = None
    log: Callable[[str], None] = print
    demand: list = field(default_factory=list)  # (event, label, bus_v, motor_demand dict, envelope dict)


# ------------------------------------------------------------------------------------------------ one run
def make_controller(kind: str, desc: RobotDescription, policy: str | None = None):
    if kind == "mpc":
        from .walk_mpc import MPCController

        return MPCController(desc)
    if kind == "rl":
        from .rl.policy import RLController

        return RLController(desc, policy)
    raise ValueError(f"unknown controller {kind!r} (mpc | rl)")


def _trial_params(sc: Scenario, trial: int, seed: int) -> tuple[float, float]:
    rnd = sc.params.get("randomize", {})
    if trial == 0 or not rnd:
        return FLOOR_FRICTION[0], 1.0
    rng = np.random.default_rng(seed * 1000 + trial)
    return float(rng.uniform(*rnd.get("friction", [FLOOR_FRICTION[0]] * 2))), \
        float(rng.uniform(*rnd.get("mass_scale", [1.0, 1.0])))


def _ramp(t: float, t0: float, ramp_s: float) -> float:
    return 0.0 if t < t0 else min(1.0, (t - t0) / max(ramp_s, 1e-9))


def simulate(job: dict):
    """Run one scenario instance. ``job`` keys: variant, controller, policy, duration, friction, mass_scale, bus_v,
    record_every, plan (command schedule, see _command), push (t, duration, force xyz), estop_t, payload
    {body: kg}, payload_at (s), stop_at_x (m), meta. Returns the RunLog."""
    from .rl.common import default_pose
    from .sim import MujocoRobot, SimConfig, run

    desc = load(variant=job.get("variant", "rs03"))
    cfg = SimConfig(friction=(job.get("friction", FLOOR_FRICTION[0]), FLOOR_FRICTION[1], FLOOR_FRICTION[2]),
                    bus_v=job.get("bus_v", 44.4), record_every=job.get("record_every", 4))
    for k in ("estop_cut_delay_s", "estop_kd_scale"):
        if k in job:
            setattr(cfg, k, job[k])
    robot = MujocoRobot(desc, cfg, mass_scale=job.get("mass_scale", 1.0))
    robot.reset(default_pose(desc))
    if job.get("push_point") is not None:
        robot.set_push(np.zeros(3), np.asarray(job["push_point"], float))
    ctrl = make_controller(job["controller"], desc, job.get("policy"))
    plan = job.get("plan", [])
    push = job.get("push")
    payload = job.get("payload") or {}
    payload_at = job.get("payload_at", 0.0)
    state = {"stopped": False, "payload_done": False, "x0": None}

    def hook(t, rob):
        if payload and not state["payload_done"] and t >= payload_at:
            for body, kg in payload.items():
                rob.add_payload(body, kg, (0.143, 0.0, 0.0))  # at the hand tip (wrist-roll link end)
            state["payload_done"] = True
        cmd = _command(plan, t)
        if job.get("stop_at_x") is not None:
            if state["x0"] is None:
                state["x0"] = float(rob.d.qpos[0])
            if rob.d.qpos[0] - state["x0"] >= job["stop_at_x"]:
                state["stopped"] = True
            if state["stopped"]:
                cmd = (0.0, 0.0, 0.0)
        rob.set_command(*cmd)
        if push is not None:
            t_p, dur, f = push
            rob.set_push(np.asarray(f, float) if t_p <= t < t_p + dur else np.zeros(3))
        if job.get("estop_t") is not None and t >= job["estop_t"]:
            rob.trigger_estop()

    def abort(st):
        if job.get("no_abort"):
            return False
        zb = RM.quat_z_axis(st.base_quat[None])[0]
        return float(zb[2]) < math.cos(math.radians(50)) or st.base_pos[2] < 0.38

    meta = {"controller": job["controller"], **job.get("meta", {}), "friction": cfg.friction[0],
            "mass_scale": job.get("mass_scale", 1.0)}
    lg = run(robot, ctrl, job["duration"], hook=hook, abort=abort, meta=meta)
    lg.meta["mass_kg"] = robot.total_mass
    return lg


def _command(plan: list, t: float) -> tuple[float, float, float]:
    """plan: list of segments {t0, t1, vx, vy, wz, ramp}; the command ramps linearly from the previous segment's
    value over ``ramp`` seconds (constant curvature: wz scales with vx when ``curv`` is set)."""
    cmd = (0.0, 0.0, 0.0)
    prev = (0.0, 0.0, 0.0)
    for seg in plan:
        if t < seg["t0"]:
            break
        tgt = (seg.get("vx", 0.0), seg.get("vy", 0.0), seg.get("wz", 0.0))
        a = _ramp(t, seg["t0"], seg.get("ramp", 0.0))
        cmd = tuple(p + a * (g - p) for p, g in zip(prev, tgt, strict=True))
        if seg.get("curv") is not None:
            cmd = (cmd[0], cmd[1], cmd[0] * seg["curv"])
        prev = tgt
        if t >= seg.get("t1", math.inf):
            cmd = (0.0, 0.0, 0.0) if seg.get("stop_after", False) else cmd
    return cmd


def bisect_job(job: dict) -> dict:
    """Bisection on push impulse for one direction (runs sequentially). Returns the tried impulses, outcomes and
    the log of the largest survived push."""
    lo, hi = 0.0, job["max_impulse"]
    tried = []
    best_log = None
    x = job.get("first", hi * 0.5)
    for _ in range(job["steps"]):
        imp = x
        f = np.array([job["dir"][0], job["dir"][1], 0.0]) * imp / job["push_dur"]
        j = dict(job["base"], push=(job["push_at"], job["push_dur"], f.tolist()))
        lg = simulate(j)
        t_f = RM.fell(lg)
        ok = t_f is None  # a fall before the push (the walk itself failed) also counts as not survived
        # "while walking": the 1 s before the push must average at least half the commanded speed
        w = lg.window(job["push_at"] - 1.0, job["push_at"])
        v_pre = float(np.mean(RM.heading_speed(w, 0.5))) if len(w.t) > 2 else 0.0
        if v_pre < 0.5 * job["walk_speed"]:
            ok = False
        tried.append((float(imp), bool(ok), t_f))
        if ok:
            lo = imp
            best_log = lg
        else:
            hi = imp
        x = 0.5 * (lo + hi)
    return {"dir": job["name"], "trial": job["trial"], "tried": tried, "held": lo, "log": best_log}


def _pool_map(fn, jobs: list, opt: Options):
    n = opt.workers or max(1, min(len(jobs), (os.cpu_count() or 4) // 2, 12))
    if n == 1 or len(jobs) == 1:
        return [fn(j) for j in jobs]
    ctx = mp.get_context("fork")
    with ctx.Pool(n) as pool:
        return pool.map(fn, jobs, chunksize=1)


# ------------------------------------------------------------------------------------------------ envelope checks
def envelope_limit_vec(a, tau: np.ndarray, om: np.ndarray, bus_v: float) -> np.ndarray:
    """Vectorised ActuatorSpec.torque_limit (no derating)."""
    w0 = a.no_load_speed(bus_v)
    wk = a.knee_fraction * w0
    aw = np.abs(om)
    lim = np.where(aw <= wk, a.peak_torque, a.peak_torque * (w0 - aw) / max(w0 - wk, 1e-9))
    lim = np.clip(lim, 0.0, a.peak_torque)
    return np.where(tau * om < 0, a.peak_torque, lim)


def envelope_check(lg, desc: RobotDescription, t1: float | None = None) -> dict:
    """For every 60 N m motor group: fraction of samples whose (demand torque, speed) lies outside the RS03 / RS04
    torque-speed envelope at 44.4 V and at 36 V, and the largest demand / available ratio."""
    w = lg.window(None, t1)
    out = {}
    groups: dict[str, list[int]] = {}
    for k, mo in enumerate(desc.motors):
        groups.setdefault(mo.group, []).append(k)
    for g in SIXTY_NM_GROUPS:
        idx = groups.get(g, [])
        if not idx:
            continue
        tau = w["motor_tau_cmd"][:, idx].ravel()
        om = w["motor_vel"][:, idx].ravel()
        row = {}
        for name in RS_CANDIDATES:
            a = desc.actuators[name]
            for v in (44.4, 36.0):
                lim = envelope_limit_vec(a, tau, om, v)
                ratio = np.abs(tau) / np.maximum(lim, 1e-6)
                row[f"{name}_{v:g}V_outside_frac"] = float(np.mean(ratio > 1.0))
                row[f"{name}_{v:g}V_worst_ratio"] = float(np.max(ratio)) if len(ratio) else 0.0
        out[g] = row
    return out


def _collect(opt: Options, desc, event: str, label: str, lg, bus_v: float, t1: float | None = None):
    if lg is None or len(lg.t) < 2:
        return
    end = t1 if t1 is not None else RM.fell(lg)
    t_f = RM.fell(lg)
    if t_f is not None:  # the last 0.5 s before a fall is the fall, not the task: keep it out of the demand
        end = min(end if end is not None else t_f, t_f - 0.5)
        if end <= lg.t[0] + 1.0:
            return
    dem = RM.motor_demand(lg, None, end)
    env = envelope_check(lg, desc, end)
    opt.demand.append({"event": event, "label": label, "bus_v": bus_v, "demand": dem, "envelope": env})


def _save(opt: Options, lg, name: str):
    if opt.save_logs is not None and lg is not None:
        lg.save(Path(opt.save_logs) / f"{name}.npz")


def _evaluate(sc: Scenario, metrics: dict) -> list[dict]:
    return [c.evaluate(metrics) for c in sc.criteria]


def _n(sc: Scenario, opt: Options) -> int:
    return opt.trials if opt.trials is not None else (1 if opt.quick else sc.trials)


def _base(kind: str, desc: RobotDescription, opt: Options, sc: Scenario, trial: int) -> dict:
    mu, ms = _trial_params(sc, trial, opt.seed)
    return {"variant": desc.variant, "controller": kind, "policy": opt.policy, "friction": mu, "mass_scale": ms,
            "meta": {"scenario": sc.id, "trial": trial + 1}}


# ------------------------------------------------------------------------------------------------ T1.1 sprint
def t11_sprint(kind, desc, sc, opt):
    P = sc.params
    speeds = P["top_speeds_m_s"] if not opt.quick else [1.0, 1.5]
    n = _n(sc, opt)
    jobs = []
    for v in speeds:
        for trial in range(n):
            for bus in ((44.4, P["empty_bus_v"]) if trial == 0 else (44.4,)):
                dur = P["settle_s"] + v / P["accel_m_s2"] + P["distance_m"] / v + P["extra_s"]
                b = _base(kind, desc, opt, sc, trial)
                b.update(duration=dur, bus_v=bus, stop_at_x=P["distance_m"], record_every=2,
                         plan=[{"t0": P["settle_s"], "vx": v, "ramp": v / P["accel_m_s2"]}])
                b["meta"].update(top_speed=v, bus=bus)
                jobs.append(b)
    logs = _pool_map(simulate, jobs, opt)
    rows = []
    for j, lg in zip(jobs, logs, strict=True):
        v, bus = j["meta"]["top_speed"], j["bus_v"]
        t_f = RM.fell(lg)
        x = lg["base_pos"][:, 0] - lg["base_pos"][0, 0]
        idx = np.flatnonzero(x >= P["distance_m"])
        done = len(idx) > 0 and (t_f is None or lg.t[idx[0]] < t_f)
        t_dist = float(lg.t[idx[0]] - P["settle_s"]) if done else None
        end = lg.t[idx[0]] if done else (t_f if t_f is not None else lg.t[-1])
        sp = RM.heading_speed(lg, 0.5)
        win = (lg.t >= P["settle_s"]) & (lg.t <= end)
        acc = np.gradient(RM.smooth(sp, lg.t, 0.5), lg.dt)
        rows.append({"top_speed": v, "bus_v": bus, "trial": j["meta"]["trial"], "completed": bool(done),
                     "fell_at_s": t_f, "time_to_distance_s": t_dist,
                     "peak_speed_m_s": float(sp[win].max()) if win.any() else 0.0,
                     "mean_speed_m_s": float(P["distance_m"] / t_dist) if t_dist else None,
                     "peak_accel_m_s2": float(acc[win].max()) if win.any() else 0.0,
                     "peak_tilt_deg": float(RM.torso_tilt_deg(lg)[win].max()) if win.any() else None,
                     "slip_m": RM.stance_slip_m(lg.window(None, end)), "distance_m": float(x[win].max()) if win.any() else 0.0})
        _collect(opt, desc, "T1.1", f"sprint {v} m/s @{bus:g} V trial {j['meta']['trial']}", lg, bus, end)
        if j["meta"]["trial"] == 1:
            _save(opt, lg, f"t1_1_sprint_{v:g}_{bus:g}V_{kind}_{desc.variant}")
        opt.log(f"  T1.1 {v:.1f} m/s @{bus:g} V trial {j['meta']['trial']}: "
                f"{'done' if done else 'FELL' if t_f else 'not reached'} peak {rows[-1]['peak_speed_m_s']:.2f} m/s")
    nom = [r for r in rows if r["bus_v"] == 44.4]
    done_nom = [r for r in nom if r["completed"]]
    max_stable = max((r["peak_speed_m_s"] for r in done_nom), default=0.0)
    empty = [r for r in rows if r["bus_v"] != 44.4 and r["completed"]]
    metrics = {"max_stable_speed_m_s": round(max_stable, 3),
               "max_stable_speed_36v_m_s": round(max((r["peak_speed_m_s"] for r in empty), default=0.0), 3),
               "highest_top_speed_completed_all_trials": max(
                   (v for v in speeds if all(r["completed"] for r in nom if r["top_speed"] == v)), default=0.0)}
    stats = {}
    for v in speeds:
        rv = [r for r in nom if r["top_speed"] == v]
        key = f"{v:g}"
        metrics[f"completion_{key}"] = round(sum(r["completed"] for r in rv) / max(len(rv), 1), 3)
        st = TrialStats.of([r["time_to_distance_s"] for r in rv if r["completed"]], higher_is_worse=True)
        stats[f"time_to_distance_{key}_s"] = st.as_dict()
        stats[f"peak_speed_{key}_m_s"] = TrialStats.of([r["peak_speed_m_s"] for r in rv]).as_dict()
        stats[f"peak_tilt_{key}_deg"] = TrialStats.of([r["peak_tilt_deg"] for r in rv], higher_is_worse=True).as_dict()
    best = [r for r in done_nom if r["peak_speed_m_s"] == max_stable]
    if best:
        b = best[0]
        metrics.update({"time_20m_s": b["time_to_distance_s"], "peak_speed_m_s": b["peak_speed_m_s"],
                        "peak_accel_m_s2": round(b["peak_accel_m_s2"], 3), "peak_tilt_deg": round(b["peak_tilt_deg"], 2),
                        "slip_m": round(b["slip_m"], 4)})
    metrics["runs"] = rows
    crit = _evaluate(sc, metrics)
    notes = [f"top speeds {speeds} m/s, ramp {P['accel_m_s2']} m/s^2, {P['distance_m']} m; trial 1 also at "
             f"{P['empty_bus_v']} V. Peak speed = 0.5 s moving average of the pelvis forward speed."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


# ------------------------------------------------------------------------------------------------ T1.3 circle
def t13_circle(kind, desc, sc, opt):
    P = sc.params
    v = P["speed_m_s"]
    rates = P["turn_rates_rad_s"] if not opt.quick else [P["figure8_rate_rad_s"]]
    n = _n(sc, opt)
    jobs = []
    t0, ramp = P["settle_s"], P["ramp_s"]
    for wz in rates:
        for sgn in (1, -1):
            for trial in range(n):
                lap = 2 * math.pi / wz
                b = _base(kind, desc, opt, sc, trial)
                b.update(duration=t0 + ramp + lap + 0.5,
                         plan=[{"t0": t0, "vx": v, "ramp": ramp, "curv": sgn * wz / v}])
                b["meta"].update(wz=sgn * wz, kind="circle")
                jobs.append(b)
    w8 = P["figure8_rate_rad_s"]
    lap8 = 2 * math.pi / w8
    for trial in range(n):
        b = _base(kind, desc, opt, sc, trial)
        b.update(duration=t0 + ramp + 2 * lap8 + 0.5,
                 plan=[{"t0": t0, "vx": v, "ramp": ramp, "curv": w8 / v},
                       {"t0": t0 + ramp + lap8, "vx": v, "ramp": 0.0, "curv": -w8 / v}])
        b["meta"].update(wz=w8, kind="figure8")
        jobs.append(b)
    logs = _pool_map(simulate, jobs, opt)
    rows = []
    for j, lg in zip(jobs, logs, strict=True):
        wz = j["meta"]["wz"]
        R = v / abs(wz)
        t_f = RM.fell(lg)
        i0 = int(np.searchsorted(lg.t, t0))
        p0 = lg["base_pos"][i0, :2]
        yaw0 = math.radians(RM.yaw_deg(lg)[i0])
        side = 1.0 if wz > 0 else -1.0
        c1 = p0 + side * R * np.array([-math.sin(yaw0), math.cos(yaw0)])
        t_end = lg.t[-1] if t_f is None else t_f
        r = {"kind": j["meta"]["kind"], "wz": wz, "trial": j["meta"]["trial"], "completed": t_f is None}
        # a lap counts only when the robot covered it: >= 70 % of the commanded path length (standing still on the
        # start point would otherwise have zero radial error)
        laps = 1 if j["meta"]["kind"] == "circle" else 2
        d_cmd = laps * 2 * math.pi * R
        d_done = RM.path_length_m(lg.window(t0, t_end))
        r["path_fraction"] = round(d_done / d_cmd, 3)
        if d_done < 0.7 * d_cmd:
            r["completed"] = False
        if j["meta"]["kind"] == "circle":
            r.update(RM.path_error_circle(lg, c1, R, t0 + ramp, t_end))
        else:
            t_sw = t0 + ramp + lap8
            e1 = RM.path_error_circle(lg, c1, R, t0 + ramp, min(t_sw, t_end))
            r.update({f"lap1_{k}": val for k, val in e1.items()})
            if t_end > t_sw + 1.0:
                i1 = int(np.searchsorted(lg.t, t_sw))
                p1 = lg["base_pos"][i1, :2]
                yaw1 = math.radians(RM.yaw_deg(lg)[i1])
                c2 = p1 - R * np.array([-math.sin(yaw1), math.cos(yaw1)])
                e2 = RM.path_error_circle(lg, c2, R, t_sw + 0.5, t_end)
                r.update({f"lap2_{k}": val for k, val in e2.items()})
                r["radial_err_rms_m"] = float(np.sqrt(0.5 * (e1.get("radial_err_rms_m", 0) ** 2 +
                                                             e2.get("radial_err_rms_m", 0) ** 2)))
            else:
                r["radial_err_rms_m"] = e1.get("radial_err_rms_m")
        rows.append(r)
        _collect(opt, desc, "T1.3", f"{r['kind']} wz {wz:+.2f} trial {r['trial']}", lg, 44.4, t_f)
        if r["trial"] == 1:
            _save(opt, lg, f"t1_3_{r['kind']}_{wz:+.2f}_{kind}_{desc.variant}")
        opt.log(f"  T1.3 {r['kind']} wz {wz:+.2f} trial {r['trial']}: {'done' if r['completed'] else 'FELL'} "
                f"err rms {r.get('radial_err_rms_m', float('nan')):.3f} m")
    circ = [r for r in rows if r["kind"] == "circle"]
    ok_rates = [w for w in rates if all(r["completed"] for r in circ if abs(abs(r["wz"]) - w) < 1e-9)]
    f8 = [r for r in rows if r["kind"] == "figure8"]
    metrics = {"max_turn_rate_rad_s": max(ok_rates, default=0.0),
               "figure8_completed": int(all(r["completed"] for r in f8)),
               "figure8_radial_err_rms_m": (round(max(r.get("radial_err_rms_m") or 9.9 for r in f8), 4)
                                            if all(r["completed"] for r in f8) else None),
               "runs": rows}
    stats = {}
    for w in rates:
        for sgn in (1, -1):
            rr = [r for r in circ if abs(r["wz"] - sgn * w) < 1e-9]
            stats[f"radial_err_rms_{sgn * w:+.2f}_m"] = TrialStats.of(
                [r.get("radial_err_rms_m") for r in rr if r["completed"]], higher_is_worse=True).as_dict()
    stats["figure8_radial_err_rms_m"] = TrialStats.of([r.get("radial_err_rms_m") for r in f8 if r["completed"]],
                                                      higher_is_worse=True).as_dict()
    crit = _evaluate(sc, metrics)
    notes = [f"speed {v} m/s; turn rates {rates} rad/s (radius = speed / rate), both directions, one lap; "
             f"figure-8 at {w8} rad/s. Radial error about the ideal circle from the start pose."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


# ------------------------------------------------------------------------------------------------ T1.5 efficiency
def t15_efficiency(kind, desc, sc, opt):
    P = sc.params
    n = _n(sc, opt)
    jobs = []
    for v in P["speeds_m_s"]:
        for trial in range(n):
            b = _base(kind, desc, opt, sc, trial)
            b.update(duration=P["stand_s"] + P["ramp_s"] + P["walk_s"],
                     plan=[{"t0": P["stand_s"], "vx": v, "ramp": P["ramp_s"]}])
            b["meta"].update(speed=v)
            jobs.append(b)
    logs = _pool_map(simulate, jobs, opt)
    rows = []
    for j, lg in zip(jobs, logs, strict=True):
        v = j["meta"]["speed"]
        t_f = RM.fell(lg)
        T = j["duration"]
        idle = RM.cost_of_transport(lg, lg.meta["mass_kg"], P["stand_s"] - P["stand_measure_s"], P["stand_s"])
        cot = RM.cost_of_transport(lg, lg.meta["mass_kg"], T - P["measure_s"], T) if t_f is None else {}
        held = bool(cot) and cot["mean_speed_m_s"] >= P["speed_tolerance"] * v
        rows.append({"speed": v, "trial": j["meta"]["trial"], "fell_at_s": t_f, "held": held,
                     "idle_power_w": idle.get("mean_bus_w"), **{k: cot.get(k) for k in (
                         "cot_electrical", "cot_mech_positive", "mean_bus_w", "mean_speed_m_s")}})
        _collect(opt, desc, "T1.5", f"walk {v} m/s trial {j['meta']['trial']}", lg, 44.4, t_f)
        opt.log(f"  T1.5 {v} m/s trial {j['meta']['trial']}: {'held' if held else 'not held'} "
                f"CoT {cot.get('cot_electrical', float('nan')):.3f} idle {idle.get('mean_bus_w', float('nan')):.0f} W")
    held = [r for r in rows if r["held"]]
    req = P["required_speed_m_s"]
    at_req = [r for r in held if r["speed"] >= req]
    pick = at_req or held
    sp = max((r["speed"] for r in pick), default=0.0)
    sel = [r for r in pick if r["speed"] == sp]
    metrics = {"idle_power_w": round(float(np.mean([r["idle_power_w"] for r in rows if r["idle_power_w"]])), 1),
               "cot_speed_m_s": sp if all(r["held"] for r in rows if r["speed"] == sp) else 0.0,
               "cot_electrical": round(float(np.mean([r["cot_electrical"] for r in sel])), 4) if sel else None,
               "cot_mech_positive": round(float(np.mean([r["cot_mech_positive"] for r in sel])), 4) if sel else None,
               "mean_bus_w": round(float(np.mean([r["mean_bus_w"] for r in sel])), 1) if sel else None,
               "runs": rows}
    stats = {"idle_power_w": TrialStats.of([r["idle_power_w"] for r in rows], higher_is_worse=True).as_dict()}
    for v in P["speeds_m_s"]:
        stats[f"cot_electrical_{v:g}"] = TrialStats.of([r["cot_electrical"] for r in rows if r["speed"] == v],
                                                       higher_is_worse=True).as_dict()
    crit = _evaluate(sc, metrics)
    notes = ["CoT = bus energy / (m g d), including actuator standby and the 30 W electronics load (U); "
             "the electro-thermal parameters are estimates (machine/actuator.py)."]
    if not at_req:
        notes.append(f"the controller did not hold {req} m/s; CoT reported at {sp} m/s.")
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


# ------------------------------------------------------------------------------------------------ T1.7 disturbance
def t17_disturbance(kind, desc, sc, opt):
    P = sc.params
    n = _n(sc, opt)
    steps = P["bisection_steps"] if not opt.quick else 3
    jobs = []
    for trial in range(n):
        for name, dvec in DIRS_PUSH.items():
            if name not in P["directions"]:
                continue
            b = _base(kind, desc, opt, sc, trial)
            b.update(duration=P["push_at_s"] + P["push_duration_s"] + P["recover_s"], record_every=2,
                     push_point=P["push_point_torso_m"],
                     plan=[{"t0": 1.0, "vx": P["walk_speed_m_s"], "ramp": 1.5}])
            b["meta"].update(direction=name)
            jobs.append({"base": b, "dir": dvec, "name": name, "trial": trial + 1, "steps": steps,
                         "max_impulse": P["max_impulse_n_s"], "push_at": P["push_at_s"],
                         "push_dur": P["push_duration_s"], "walk_speed": P["walk_speed_m_s"]})
    res = _pool_map(bisect_job, jobs, opt)
    per_dir: dict[str, list[float]] = {}
    for r in res:
        per_dir.setdefault(r["dir"], []).append(r["held"])
        if r["log"] is not None:
            _collect(opt, desc, "T1.7", f"push {r['dir']} {r['held']:.1f} N s trial {r['trial']}", r["log"], 44.4,
                     RM.fell(r["log"]))
            if r["trial"] == 1:
                _save(opt, r["log"], f"t1_7_push_{r['dir']}_{kind}_{desc.variant}")
        opt.log(f"  T1.7 {r['dir']:5s} trial {r['trial']}: held {r['held']:.1f} N s  tried "
                f"{[(round(a, 1), b) for a, b, _ in r['tried']]}")
    metrics = {f"impulse_{d}_n_s": round(min(v), 2) for d, v in per_dir.items()}
    metrics["min_impulse_n_s"] = round(min(metrics.values()), 2) if metrics else 0.0
    walked = all(not (t is not None and t < P["push_at_s"]) for r in res for _, _, t in r["tried"])
    metrics["walk_before_push_ok"] = walked
    metrics["bisection"] = [{"dir": r["dir"], "trial": r["trial"], "tried": r["tried"]} for r in res]
    stats = {f"impulse_{d}_n_s": TrialStats.of(v).as_dict() for d, v in per_dir.items()}
    crit = _evaluate(sc, metrics)
    notes = [f"walking at {P['walk_speed_m_s']} m/s, chest push for {P['push_duration_s']} s, {steps} bisection "
             f"steps per direction in [0, {P['max_impulse_n_s']}] N s; survive = no fall within {P['recover_s']} s."]
    if not walked:
        notes.append("some runs fell before the push (the walk itself failed): those count as not survived.")
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


# ------------------------------------------------------------------------------------------------ T1.4 endurance
def t14_endurance(kind, desc, sc, opt):
    from ..machine.actuator import MotorBank

    P = sc.params
    plan, t = [], 1.0
    seg_times = []
    for name, dur, vx, wz in P["cycle"]:
        plan.append({"t0": t, "vx": vx, "wz": wz, "ramp": 1.0})
        seg_times.append((name, t, t + dur))
        t += dur
    carry = next((s for s in seg_times if s[0] == "carry"), None)
    b = _base(kind, desc, opt, sc, 0)
    b.update(duration=t, plan=plan, record_every=4,
             payload={"left_hand": P["carry_kg_per_hand"], "right_hand": P["carry_kg_per_hand"]} if carry else None,
             payload_at=(carry[1] - 4.0) if carry else 0.0)  # picked up while standing in the stop segment
    lg = simulate(b)
    _save(opt, lg, f"t1_4_cycle_{kind}_{desc.variant}")
    t_f = RM.fell(lg)
    T = float(lg.t[-1] - lg.t[0])
    e = RM.energy_j(lg)
    d = RM.path_length_m(lg)
    p_mean = e / T
    metrics: dict = {"cycle_s": round(T, 2), "cycle_energy_j": round(e, 1), "cycle_distance_m": round(d, 2),
                     "mean_bus_w": round(p_mean, 1), "fell_in_cycle_at_s": t_f, "extrapolated": True}
    _collect(opt, desc, "T1.4", "duty cycle", lg, 44.4, t_f)
    d_cmd = sum(dur * vx for _, dur, vx, _ in P["cycle"])
    metrics["commanded_distance_m"] = round(d_cmd, 2)
    if t_f is None and d < 0.5 * d_cmd:
        metrics.update({"runtime_h": 0.0, "limiting_factor": f"did not follow the duty cycle (walked {d:.1f} of "
                        f"{d_cmd:.0f} m)", "distance_km": 0.0})
        crit = _evaluate(sc, metrics)
        return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, {}, 1,
                          notes=["the robot did not walk the duty cycle; an extrapolated runtime would be the "
                                 "standing runtime, not the endurance asked for."])
    if t_f is not None:
        metrics.update({"runtime_h": round(t_f / 3600, 5), "limiting_factor": "fall in the simulated cycle",
                        "distance_km": round(d / 1000, 4)})
        crit = _evaluate(sc, metrics)
        return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, {}, 1,
                          notes=["the robot fell during the simulated duty cycle; nothing to extrapolate."])
    usable_j = P["pack_wh"] * 3600 * P["usable_fraction"]
    t_batt = usable_j / p_mean
    # thermal: repeat the logged torque / speed profile through both temperature models
    specs = [desc.actuators[mo.actuator] for mo in desc.motors]
    dt = float(np.median(np.diff(lg.t)))
    tau, om = lg["motor_tau"], lg["motor_vel"]
    t_max = min(P["max_extrapolate_h"] * 3600, 1.2 * t_batt)
    curves, t_therm, why = {}, math.inf, None
    for model in ("first_order", "two_node"):
        bank = MotorBank(specs, model=model)
        bank.reset()
        tt, peak_prev = 0.0, None
        rec_t, rec = [], []
        n_cycles = int(math.ceil(t_max / T))
        for c in range(n_cycles):
            for k in range(len(lg.t)):
                bank.step(tau[k], om[k], dt)
            tt += T
            rec_t.append(tt)
            rec.append(bank.temp.copy())
            over = bank.temp >= bank.t_derate
            if over.any() and tt < t_therm:
                t_therm = tt
                why = f"{desc.motors[int(np.argmax(bank.temp - bank.t_derate))].name} reaches the derating " \
                      f"temperature ({model} model)"
                break
            peak = bank.temp.max()
            if peak_prev is not None and abs(peak - peak_prev) < 0.01 and c > 5:
                break  # periodic steady state
            peak_prev = peak
        curves[model] = {"t_s": rec_t, "temp_c": np.array(rec).round(2).tolist()}
    runtime = min(t_batt, t_therm)
    limit = "battery cutoff" if t_batt <= t_therm else why
    final = np.array(curves["first_order"]["temp_c"][-1])
    hot = int(np.argmax(final))
    metrics.update({"runtime_h": round(runtime / 3600, 3), "battery_runtime_h": round(t_batt / 3600, 3),
                    "thermal_limit_h": round(t_therm / 3600, 3) if math.isfinite(t_therm) else None,
                    "limiting_factor": limit, "distance_km": round(d * runtime / T / 1000, 3),
                    "hottest_motor": desc.motors[hot].name, "hottest_temp_c": float(final[hot]),
                    "steady_temp_c": {desc.motors[i].name: float(final[i]) for i in range(len(final))},
                    "temperature_curves": curves})
    crit = _evaluate(sc, metrics)
    notes = [f"EXTRAPOLATED from one simulated {T:.0f} s duty cycle: battery = {P['pack_wh']} Wh x "
             f"{P['usable_fraction']} / mean bus power; thermal = the cycle's torque / speed profile repeated "
             "through the first-order and two-node models (estimated parameters) until derating or steady state. "
             "No pack sag, no SoC-dependent speed derating."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, {}, 1, notes=notes)


# ------------------------------------------------------------------------------------------------ T0.3 e-stop
def t03_estop(kind, desc, sc, opt):
    P = sc.params
    conds = P["conditions"] if not opt.quick else ["standing"]
    n = _n(sc, opt)
    jobs = []
    for cond in conds:
        for trial in range(n):
            b = _base(kind, desc, opt, sc, trial)
            b.update(duration=P["trigger_at_s"] + P["after_s"], estop_t=P["trigger_at_s"], record_every=1,
                     estop_cut_delay_s=P["cut_delay_s"], estop_kd_scale=P["estop_kd_scale"], no_abort=True)
            if cond.startswith("walking"):
                b["plan"] = [{"t0": 0.8, "vx": float(cond.split("_")[1]), "ramp": 1.0}]
            if cond.startswith("carrying"):
                b["payload"] = {"left_hand": P["payload_kg_per_hand"], "right_hand": P["payload_kg_per_hand"]}
            b["meta"].update(condition=cond)
            jobs.append(b)
    logs = _pool_map(simulate, jobs, opt)
    rows = []
    for j, lg in zip(jobs, logs, strict=True):
        ev = {e["kind"]: e["t"] for e in lg.events}
        tt = ev.get("estop_trigger")
        r = {"condition": j["meta"]["condition"], "trial": j["meta"]["trial"],
             "fell_before_trigger": (RM.fell(lg) or 1e9) < (tt or 0)}
        if tt is not None:
            r["t_damp_ms"] = (ev.get("damping_active", math.nan) - tt) * 1e3
            r["t_contactor_open_ms"] = (ev.get("contactor_open", math.nan) - tt) * 1e3
            r["t_bus_safe_s"] = ev.get("bus_safe", math.nan) - tt
            z = lg["base_pos"][:, 2]
            i_t = int(np.searchsorted(lg.t, tt))
            i_c = int(np.searchsorted(lg.t, ev.get("contactor_open", lg.t[-1])))
            r["pelvis_drop_damp_m"] = float(z[i_t] - z[i_t:i_c + 1].min())
            r["pelvis_speed_at_cut_m_s"] = float(np.linalg.norm(lg["base_linvel"][min(i_c, len(z) - 1)]))
            r["pelvis_drop_total_m"] = float(z[i_t] - z[i_t:].min())
            r["fell_after"] = bool(RM.fell(lg.window(tt, None)) is not None)
        rows.append(r)
        opt.log(f"  T0.3 {r['condition']} trial {r['trial']}: damp {r.get('t_damp_ms', math.nan):.1f} ms, contactor "
                f"{r.get('t_contactor_open_ms', math.nan):.0f} ms, bus safe {r.get('t_bus_safe_s', math.nan):.2f} s, "
                f"drop while damping {r.get('pelvis_drop_damp_m', math.nan):.3f} m")
    metrics = {k: round(float(np.nanmax([r.get(k, math.nan) for r in rows])), 4)
               for k in ("t_damp_ms", "t_contactor_open_ms", "t_bus_safe_s", "pelvis_drop_damp_m",
                         "pelvis_speed_at_cut_m_s")}
    metrics["runs"] = rows
    stats = {k: TrialStats.of([r.get(k) for r in rows], higher_is_worse=True).as_dict()
             for k in ("t_damp_ms", "t_bus_safe_s", "pelvis_drop_damp_m")}
    crit = _evaluate(sc, metrics)
    notes = [f"damping latency {1e3 * 0.002:.0f} ms (Prop: one 1 kHz cycle + CAN), cut after {P['cut_delay_s']} s + "
             "15 ms contactor drop-out (P), bus bleed time constant 0.3 s (U: capacitance not in the research). The "
             "times are the modelled sequence; the hardware test measures them. After the cut the robot is unpowered "
             "and sinks / falls (pelvis_drop_total_m in runs)."]
    return TestResult(sc.id, sc.name, sc.tier, TestResult.status_from(crit), metrics, crit, stats, n, notes=notes)


RUNNERS = {"sprint": t11_sprint, "circle": t13_circle, "efficiency": t15_efficiency, "disturbance": t17_disturbance,
           "endurance": t14_endurance, "estop": t03_estop}


# ------------------------------------------------------------------------------------------------ actuator report
def actuator_report(desc: RobotDescription, demand: list) -> dict:
    """Per motor group over the dynamic events: peak / RMS torque demand, peak / RMS speed, peak temperatures, envelope
    exceedance vs RS03 / RS04 at 44.4 / 36 V; peak bus current and the equivalent SPEC 5.1 simultaneity factor."""
    groups: dict[str, list[int]] = {}
    for k, mo in enumerate(desc.motors):
        groups.setdefault(mo.group, []).append(k)
    dyn = [d for d in demand if d["event"] in ("T1.1", "T1.3", "T1.5", "T1.7", "T1.4") and d["demand"]]
    rows = []
    for g, idx in groups.items():
        a = desc.actuators[desc.motors[idx[0]].actuator]
        row = {"group": g, "motors": len(idx), "actuator": a.name, "peak_nm": a.peak_torque, "rated_nm": a.rated_torque}
        if not dyn:
            rows.append(row)
            continue

        def mx(key, src=dyn, idx=idx):
            vals = [float(np.max(np.asarray(d["demand"][key])[idx])) for d in src if key in d["demand"]]
            return max(vals) if vals else None

        def arg(key, src=dyn, idx=idx):
            best, lab = -1.0, None
            for d in src:
                if key in d["demand"]:
                    v = float(np.max(np.asarray(d["demand"][key])[idx]))
                    if v > best:
                        best, lab = v, d["label"]
            return lab

        nom = [d for d in dyn if d["bus_v"] == 44.4]
        row.update({"tau_peak_nm": mx("tau_peak"), "tau_peak_event": arg("tau_peak"),
                    "tau_rms_nm": mx("tau_rms", nom), "vel_peak_rad_s": mx("vel_peak"),
                    "vel_peak_event": arg("vel_peak"), "vel_rms_rad_s": mx("vel_rms", nom),
                    "sat_frac_max": mx("sat_frac"), "temp_peak_c": mx("temp_peak"),
                    "temp_burst_peak_c": mx("temp_burst_peak")})
        for k in ("tau_peak_nm", "tau_rms_nm", "vel_peak_rad_s", "vel_rms_rad_s", "sat_frac_max", "temp_peak_c",
                  "temp_burst_peak_c"):
            if row.get(k) is not None:
                row[k] = round(row[k], 3)
        if g in SIXTY_NM_GROUPS:
            for name in RS_CANDIDATES:
                spec = desc.actuators[name]
                for v in (44.4, 36.0):
                    key = f"{name}_{v:g}V"
                    outs = [d["envelope"].get(g, {}).get(f"{key}_outside_frac", 0.0) for d in dyn]
                    worst = [d["envelope"].get(g, {}).get(f"{key}_worst_ratio", 0.0) for d in dyn]
                    row[f"{key}_outside_frac_max"] = round(max(outs), 4)
                    row[f"{key}_worst_ratio"] = round(max(worst), 3)
                    row[f"{key}_no_load_rad_s"] = round(spec.no_load_speed(v), 2)
                row[f"{name}_peak_nm"] = spec.peak_torque
                row[f"{name}_rated_nm"] = spec.rated_torque
                if row.get("tau_rms_nm") is not None:
                    row[f"rms_vs_{name}_rated"] = round(row["tau_rms_nm"] / spec.rated_torque, 3)
                row[f"peak_vs_{name}_peak"] = round((row["tau_peak_nm"] or 0) / spec.peak_torque, 3)
        rows.append(row)
    bus = [(d["demand"]["bus_current_peak_a"], d["label"], d["demand"].get("bus_over_100a_s", 0.0)) for d in dyn]
    out = {"groups": rows}
    if bus:
        pk, lab, dur = max(bus)
        # SPEC 5.1 DC bound, legs; rs04k (RS04 at the 2 knees only) = rs03 + half the rs03 -> rs04 step (4 slots)
        legs_bound = {"rs03": 495.0, "rs04": 658.0, "rs04k": 576.5}[desc.variant]
        rest_bound = 445.0 + 124.0
        out.update({"bus_current_peak_a": round(pk, 1), "bus_current_peak_event": lab,
                    "bus_over_100a_longest_s": round(max(b[2] for b in bus), 3),
                    "bus_current_peak_by_event": {lab_: round(v, 1) for v, lab_, _ in sorted(bus, reverse=True)[:8]},
                    "equivalent_k_leg": round(max(pk - 0.1 * rest_bound, 0.0) / legs_bound, 3),
                    "spec_design_a": {"rs03": 210.0, "rs04": 255.0, "rs04k": 232.5}[desc.variant],
                    "regen_current_min_a": round(min(d["demand"]["bus_current_min_a"] for d in dyn), 1)})
    sprints = {}
    for d in dyn:
        if d["event"] == "T1.1":
            top = float(d["label"].split()[1])
            key = (top, d["bus_v"])
            env = d["envelope"]
            worst_out = max((env.get(g, {}).get(f"RS03_{d['bus_v']:g}V_outside_frac", 0.0)
                             for g in ("hip_pitch", "knee", "hip_roll")), default=0.0)
            sat = float(np.max(np.asarray(d["demand"]["sat_frac"])[groups["knee"] + groups["hip_pitch"]]))
            prev = sprints.get(key, (0.0, 0.0))
            sprints[key] = (max(prev[0], worst_out), max(prev[1], sat))
    out["sprint_rs03_envelope"] = [{"top_speed": k[0], "bus_v": k[1], "rs03_outside_frac": round(v[0], 4),
                                    "knee_hip_sat_frac": round(v[1], 4)} for k, v in sorted(sprints.items())]
    return out


# ------------------------------------------------------------------------------------------------ driver
def run_tier1(controller: str = "mpc", variant: str = "rs03", out: Path | str | None = None,
              options: Options | None = None) -> Scorecard:
    opt = options or Options()
    desc = load(variant=variant)
    scen = [s for s in load_dir(SCENARIOS) if s.tier in (1, 2) or s.id == "T0.3"]
    if opt.events:
        scen = [s for s in scen if s.id in opt.events or not s.runnable]
    meta = {"robot": desc.name, "variant": variant, "variant_label": desc.raw["variants"][variant]["label"],
            "controller": controller, "mass_kg": round(desc.total_mass(), 3), "bus_v": desc.bus["nominal_v"],
            "quick": opt.quick, "simulator": "mujoco", "electronics_w": desc.raw.get("electronics_w")}
    if controller == "rl":
        from .rl.policy import default_policy

        p = Path(opt.policy) if opt.policy else default_policy(variant)
        meta["policy"] = str(p)
    card = Scorecard(f"humanoid-oss Tier 1 (simulation), controller {controller}, variant {variant}", meta=meta)
    t0 = time.time()
    for sc in scen:
        if not sc.runnable:
            card.add(TestResult(sc.id, sc.name, sc.tier, "STUB", needs=list(sc.needs), trial_count=0,
                                notes=[" ".join(sc.description.split())]))
            continue
        opt.log(f"{sc.id} {sc.name} ({controller}, {variant}) ...")
        ts = time.time()
        r = RUNNERS[sc.kind](controller, desc, sc, opt)
        r.notes.append(f"wall time {time.time() - ts:.0f} s")
        card.add(r)
        opt.log(f"{sc.id} {sc.name}: {r.status}")
    card.meta["actuator_report"] = actuator_report(desc, opt.demand)
    card.meta["wall_s"] = round(time.time() - t0, 1)
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        card.write_json(out / "scorecard.json")
        (out / "scorecard.md").write_text(markdown(card))
    return card


def _f(x, nd=2):
    if x is None:
        return "-"
    if isinstance(x, (bool, np.bool_)):
        return "yes" if x else "no"
    if isinstance(x, (int, float, np.floating)):
        return f"{float(x):.{nd}f}"
    return str(x)


def markdown(card: Scorecard) -> str:
    m = card.meta
    lines = [f"# {card.title}", "",
             f"{m['variant_label']}. Mass {m['mass_kg']} kg. Bus {m['bus_v']} V. Controller `{m['controller']}`"
             + (f" (policy `{Path(m['policy']).name}`)" if m.get("policy") else "") + ". Overall: "
             f"**{'PASS' if card.passed else 'FAIL'}** ({', '.join(f'{v} {k}' for k, v in card.counts().items() if v)}).",
             "", card.markdown_table(), ""]
    by = {r.id: r for r in card.results}
    s = by.get("T1.1")
    if s and s.status != "STUB":
        lines += ["## T1.1 Sprint runs", "", "| Top speed | Bus V | Trial | Result | Time to 20 m | Peak speed | Peak accel | Peak tilt | Slip |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in s.metrics.get("runs", []):
            res = "completed" if r["completed"] else (f"fell at {r['fell_at_s']:.1f} s" if r["fell_at_s"] else "not reached")
            lines.append(f"| {r['top_speed']} | {r['bus_v']:g} | {r['trial']} | {res} | {_f(r['time_to_distance_s'])} s | "
                         f"{_f(r['peak_speed_m_s'])} | {_f(r['peak_accel_m_s2'])} | {_f(r['peak_tilt_deg'], 1)} | {_f(r['slip_m'], 3)} |")
        lines.append("")
    ar = m.get("actuator_report") or {}
    if ar.get("groups"):
        lines += ["## Actuator demand in the dynamic events (T1.1, T1.3, T1.4, T1.5, T1.7)", "",
                  "| Group | Fitted | Peak τ N·m (event) | RMS τ | Peak ω rad/s (event) | RMS ω | Sat. frac | T first-order °C | T burst °C | RS03 outside 44.4 / 36 V | RS04 outside 44.4 / 36 V |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in ar["groups"]:
            o3 = f"{_f(r.get('RS03_44.4V_outside_frac_max'), 3)} / {_f(r.get('RS03_36V_outside_frac_max'), 3)}" if "RS03_36V_outside_frac_max" in r else "-"
            o4 = f"{_f(r.get('RS04_44.4V_outside_frac_max'), 3)} / {_f(r.get('RS04_36V_outside_frac_max'), 3)}" if "RS04_36V_outside_frac_max" in r else "-"
            lines.append(f"| {r['group']} | {r['actuator']} | {_f(r.get('tau_peak_nm'), 1)} ({r.get('tau_peak_event', '-')}) | "
                         f"{_f(r.get('tau_rms_nm'), 1)} | {_f(r.get('vel_peak_rad_s'), 1)} ({r.get('vel_peak_event', '-')}) | "
                         f"{_f(r.get('vel_rms_rad_s'), 1)} | {_f(r.get('sat_frac_max'), 3)} | {_f(r.get('temp_peak_c'), 1)} | "
                         f"{_f(r.get('temp_burst_peak_c'), 1)} | {o3} | {o4} |")
        lines.append("")
        if "bus_current_peak_a" in ar:
            lines += [f"Peak bus current **{ar['bus_current_peak_a']} A** ({ar['bus_current_peak_event']}); longest "
                      f"stretch above 100 A {ar['bus_over_100a_longest_s']} s; most negative (regen) "
                      f"{ar['regen_current_min_a']} A. SPEC 5.1 design value {ar['spec_design_a']} A assumed k_leg = 0.30; "
                      f"the simulated peak corresponds to k_leg = {ar['equivalent_k_leg']}.", ""]
        if ar.get("sprint_rs03_envelope"):
            lines += ["RS03 envelope in the sprint (hip pitch, hip roll, knee; fraction of samples outside, and "
                      "saturation of the fitted actuator):", "", "| Top speed | Bus V | RS03 outside | knee / hip sat. |",
                      "|---|---|---|---|"]
            for r in ar["sprint_rs03_envelope"]:
                lines.append(f"| {r['top_speed']} | {r['bus_v']:g} | {r['rs03_outside_frac']} | {r['knee_hip_sat_frac']} |")
            lines.append("")
    for r in card.results:
        if r.notes:
            lines.append(f"**{r.id} {r.name}.** " + " ".join(r.notes))
            lines.append("")
    lines.append("Pass marks tagged Prop are proposals, O owner decisions. T1.4 is extrapolated, not simulated end to end.")
    return "\n".join(lines) + "\n"


def compare(cards: dict[str, dict]) -> str:
    """Markdown comparison of scorecard JSONs {label: card dict}."""
    keys = [("T0.3", "t_damp_ms", "E-stop: trigger to damping (ms)"),
            ("T0.3", "pelvis_drop_damp_m", "E-stop: pelvis drop while damping (m)"),
            ("T1.1", "max_stable_speed_m_s", "Sprint: highest stable speed (m/s)"),
            ("T1.1", "max_stable_speed_36v_m_s", "Sprint at 36 V: highest stable speed (m/s)"),
            ("T1.1", "time_20m_s", "Sprint: time to 20 m at that speed (s)"),
            ("T1.3", "max_turn_rate_rad_s", "Circle: max sustained turn rate at 0.5 m/s (rad/s)"),
            ("T1.3", "figure8_completed", "Figure-8 completed"),
            ("T1.3", "figure8_radial_err_rms_m", "Figure-8 radial error RMS (m)"),
            ("T1.5", "idle_power_w", "Idle standing power (W)"),
            ("T1.5", "cot_speed_m_s", "CoT measured at (m/s)"),
            ("T1.5", "cot_electrical", "Cost of transport, electrical"),
            ("T1.5", "cot_mech_positive", "Cost of transport, positive mechanical"),
            ("T1.7", "min_impulse_n_s", "Push: worst-direction impulse survived (N s)"),
            ("T1.4", "runtime_h", "Endurance (extrapolated): runtime (h)"),
            ("T1.4", "limiting_factor", "Endurance: limiting factor"),
            ("T1.4", "mean_bus_w", "Endurance: mean bus power over the cycle (W)")]
    labels = list(cards)
    lines = ["# humanoid-oss: controller comparison (simulation)", "",
             "| Metric | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for tid, k, name in keys:
        vals = []
        for lab in labels:
            res = {r["id"]: r for r in cards[lab]["results"]}
            vals.append(_f(res.get(tid, {}).get("metrics", {}).get(k), 3))
        lines.append(f"| {name} | " + " | ".join(vals) + " |")
    tids = sorted({r["id"] for lab in labels for r in cards[lab]["results"]},
                  key=lambda s: tuple(int(p) for p in s.lstrip("T").split(".")))
    for tid in tids:
        sts = []
        for lab in labels:
            res = {r["id"]: r for r in cards[lab]["results"]}
            sts.append(res.get(tid, {}).get("status", "-"))
        name = next((r["name"] for lab in labels for r in cards[lab]["results"] if r["id"] == tid), "")
        lines.append(f"| {tid} {name} status | " + " | ".join(sts) + " |")
    lines.append("| Bus current peak (A) | " + " | ".join(
        _f(cards[lab]["meta"].get("actuator_report", {}).get("bus_current_peak_a"), 1) for lab in labels) + " |")
    lines.append("| Equivalent SPEC 5.1 k_leg | " + " | ".join(
        _f(cards[lab]["meta"].get("actuator_report", {}).get("equivalent_k_leg"), 3) for lab in labels) + " |")
    lines.append("| Card status | " + " | ".join(
        ("PASS" if cards[lab]["pass"] else "FAIL") + f" {cards[lab]['counts']}" for lab in labels) + " |")
    lines += ["", "## Actuator sizing: the 60 N·m joint groups over the dynamic events", "",
              "Peak / RMS torque demand (N·m), peak speed (rad/s), share of samples outside the RS03 and RS04 "
              "torque–speed envelopes at 44.4 V and 36 V, and peak winding temperature (first-order / two-node, °C). "
              "RS03: 60 N·m peak, 20.5 rated, 19.4 / 15.7 rad/s no-load at 44.4 / 36 V. RS04: 120 / 37.5 N·m, same "
              "no-load speed.", ""]
    for lab in labels:
        ar = cards[lab]["meta"].get("actuator_report") or {}
        res = {r["id"]: r for r in cards[lab]["results"]}
        steady = res.get("T1.4", {}).get("metrics", {}).get("steady_temp_c") or {}
        lines += [f"### {lab}", "",
                  "| Group | Fitted | Peak τ | RMS τ | RMS / RS03 rated | RMS / RS04 rated | Peak ω | RS03 out 44.4 / 36 V | "
                  "RS04 out 44.4 / 36 V | T peak 1st / 2-node | T1.4 steady (extrap.) |", "|---|" + "---|" * 10]
        for r in ar.get("groups", []):
            if r["group"] not in SIXTY_NM_GROUPS or r.get("tau_peak_nm") is None:
                continue
            st = [v for k, v in steady.items() if k.endswith(r["group"])]
            lines.append(
                f"| {r['group']} | {r['actuator']} | {_f(r.get('tau_peak_nm'), 1)} | {_f(r.get('tau_rms_nm'), 1)} | "
                f"{_f(r.get('rms_vs_RS03_rated'))} | {_f(r.get('rms_vs_RS04_rated'))} | {_f(r.get('vel_peak_rad_s'), 1)} | "
                f"{_f(r.get('RS03_44.4V_outside_frac_max'), 3)} / {_f(r.get('RS03_36V_outside_frac_max'), 3)} | "
                f"{_f(r.get('RS04_44.4V_outside_frac_max'), 3)} / {_f(r.get('RS04_36V_outside_frac_max'), 3)} | "
                f"{_f(r.get('temp_peak_c'), 0)} / {_f(r.get('temp_burst_peak_c'), 0)} | {_f(max(st) if st else None, 0)} |")
        if ar.get("sprint_rs03_envelope"):
            lines.append("")
            lines.append("Sprint, by top speed: " + "; ".join(
                f"{r['top_speed']} m/s @{r['bus_v']:g} V: RS03 outside {r['rs03_outside_frac']}, sat {r['knee_hip_sat_frac']}"
                for r in ar["sprint_rs03_envelope"]))
        lines.append("")
    return "\n".join(lines) + "\n"


__all__ = ["Options", "run_tier1", "compare", "simulate", "actuator_report", "Criterion"]
