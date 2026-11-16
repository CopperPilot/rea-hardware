"""Tier 1 suite: scenarios, command schedule, log-only metrics, the actuator report, and a short e-stop run.
The simulation parts skip without MuJoCo."""

from __future__ import annotations

import math

import numpy as np
import pytest

from rea_hardware.machine.runlog import LogRecorder
from rea_hardware.machine.scenario import load_dir
from rea_hardware.robot import metrics as RM
from rea_hardware.robot.description import load
from rea_hardware.robot.log import schema
from rea_hardware.robot.tier1 import SCENARIOS, _command, actuator_report, compare


def test_tier1_and_tier2_scenarios():
    sc = load_dir(SCENARIOS)
    ids = [s.id for s in sc if s.tier == 1]
    assert ids == [f"T1.{i}" for i in range(1, 11)]
    assert [s.id for s in sc if s.tier == 2] == [f"T2.{i}" for i in range(1, 8)]
    runnable = {s.id for s in sc if s.runnable}
    assert runnable == {"T0.1", "T0.2", "T0.3", "T0.4", "T0.5", "T1.1", "T1.3", "T1.4", "T1.5", "T1.7"}
    assert all(s.needs for s in sc if not s.runnable)
    by = {s.id: s for s in sc}
    assert by["T1.1"].params["top_speeds_m_s"][-1] == 2.5  # owner decision: push the sprint toward 2.5 m/s
    assert by["T1.1"].criteria[0].limit == 1.5 and by["T1.1"].criteria[0].tag == "O"


def test_command_schedule_ramps_and_curvature():
    plan = [{"t0": 1.0, "vx": 1.0, "ramp": 2.0}, {"t0": 5.0, "vx": 0.5, "ramp": 0.0, "curv": 1.0}]
    assert _command(plan, 0.5) == (0.0, 0.0, 0.0)
    assert _command(plan, 2.0)[0] == pytest.approx(0.5)
    assert _command(plan, 4.0) == pytest.approx((1.0, 0.0, 0.0))
    assert _command(plan, 6.0) == pytest.approx((0.5, 0.0, 0.5))  # wz = vx * curvature


def _synthetic_log(desc, T=4.0, dt=0.01, v=1.0, wz=0.0, p_bus=300.0):
    jn = desc.joint_names
    mn = [m.name for m in desc.motors]
    rec = LogRecorder(schema(jn, mn), {"source": "test"})
    n = len(jn)
    R = 1.0 if wz == 0 else v / wz
    for k in range(int(T / dt)):
        t = k * dt
        if wz == 0:
            pos, yaw, vel = np.array([v * t, 0, 0.7]), 0.0, np.array([v, 0, 0])
        else:
            yaw = wz * t
            pos = np.array([R * math.sin(yaw), R * (1 - math.cos(yaw)), 0.7])
            vel = np.array([v * math.cos(yaw), v * math.sin(yaw), 0])
        quat = np.array([math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)])
        tau = np.full(n, 10.0)
        tau[3] = 50.0 * math.sin(6 * t)
        wm = np.full(n, 2.0)
        rec.add(t, {"q": np.zeros(n), "qd": np.zeros(n), "tau_cmd": tau, "tau": tau, "motor_tau_cmd": tau,
                    "motor_tau": tau, "motor_vel": wm, "motor_current": tau / 2, "motor_temp": np.full(n, 40.0),
                    "motor_temp_burst": np.full(n, 45.0), "motor_loss": np.ones(n), "cmd_vel": [v, 0, wz],
                    "base_pos": pos, "base_quat": quat, "base_linvel": vel, "base_angvel": [0, 0, wz],
                    "com": pos, "foot_force": [150, 150], "foot_pos": np.r_[pos[:2], 0, pos[:2], 0],
                    "cop": pos, "gravity": [0, 0, -9.81], "ext_force": np.zeros(3), "bus_voltage": 44.4,
                    "bus_current": p_bus / 44.4, "bus_power": p_bus})
    return rec.to_log()


def test_dynamic_metrics_from_a_log():
    desc = load()
    lg = _synthetic_log(desc)
    assert RM.heading_speed(lg)[200] == pytest.approx(1.0, abs=1e-6)
    cot = RM.cost_of_transport(lg, 30.0, 1.0, 3.0)
    assert cot["distance_m"] == pytest.approx(2.0, abs=0.02)
    assert cot["cot_electrical"] == pytest.approx(300 * 2.0 / (30 * 9.81 * 2.0), rel=0.02)
    assert RM.fell(lg) is None
    assert RM.stance_slip_m(lg) == pytest.approx(2 * lg["base_pos"][-1, 0], rel=0.02)  # "sliding" feet in this log
    dem = RM.motor_demand(lg)
    assert dem["tau_peak"][3] == pytest.approx(50.0, abs=0.1) and dem["tau_rms"][0] == pytest.approx(10.0)
    assert dem["bus_current_peak_a"] == pytest.approx(300 / 44.4) and dem["temp_burst_peak"][0] == 45.0
    circ = _synthetic_log(desc, T=6.0, v=0.5, wz=0.5)
    e = RM.path_error_circle(circ, np.array([0.0, 1.0]), 1.0, 0.0, 6.0)
    assert e["radial_err_max_m"] < 1e-6 and e["yaw_rate_mean"] == pytest.approx(0.5, abs=0.01)


def test_actuator_report_and_comparison():
    from rea_hardware.robot.tier1 import envelope_check

    desc = load()
    lg = _synthetic_log(desc)
    dem = RM.motor_demand(lg)
    env = envelope_check(lg, desc)
    assert env["knee"]["RS03_44.4V_outside_frac"] == 0.0  # 50 N m at 2 rad/s is inside RS03
    rep = actuator_report(desc, [{"event": "T1.1", "label": "sprint 1.0 m/s @44.4 V trial 1", "bus_v": 44.4,
                                  "demand": dem, "envelope": env}])
    knee = next(r for r in rep["groups"] if r["group"] == "knee")
    assert knee["tau_peak_nm"] == pytest.approx(50.0, abs=0.1) and knee["peak_vs_RS03_peak"] < 1.0
    assert rep["bus_current_peak_a"] == pytest.approx(300 / 44.4, abs=0.1)
    assert rep["equivalent_k_leg"] == 0.0  # 6.8 A is below the 0.1 x (arms + torso) term
    card = {"meta": {"controller": "mpc", "actuator_report": rep}, "pass": False, "counts": {"FAIL": 1},
            "results": [{"id": "T1.1", "name": "Sprint", "status": "FAIL", "metrics": {"max_stable_speed_m_s": 1.2}}]}
    md = compare({"mpc": card, "rl": card})
    assert "| Sprint: highest stable speed (m/s) | 1.200 | 1.200 |" in md


def test_estop_damp_then_cut():
    pytest.importorskip("mujoco")
    pytest.importorskip("quadprog")
    from rea_hardware.robot.tier1 import simulate

    lg = simulate({"controller": "mpc", "duration": 1.6, "estop_t": 0.5, "estop_cut_delay_s": 0.5,
                   "record_every": 1, "no_abort": True})
    ev = {e["kind"]: e["t"] for e in lg.events}
    assert ev["damping_active"] - ev["estop_trigger"] == pytest.approx(0.002, abs=1e-6)
    assert ev["contactor_open"] - ev["estop_trigger"] == pytest.approx(0.515, abs=1e-6)
    assert ev["bus_safe"] - ev["estop_trigger"] < 1.0
    w = lg.window(ev["damping_active"] + 0.002, ev["contactor_open"] - 0.002)
    kd = 4.0 * np.array([load().gains[j.group][1] for j in load().joints])
    assert np.allclose(w["tau_cmd"], -kd * w["qd"], atol=1e-9)  # damping law on every joint
    after = lg.window(ev["contactor_open"] + 0.001, None)
    assert np.all(after["motor_tau"] == 0) and np.all(after["bus_power"] == 0)
