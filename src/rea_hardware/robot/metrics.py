"""Metric functions computed from a humanoid-oss run log only (robot/log.py schema). The same functions score a
hardware log. Nothing here touches the simulator.
"""

from __future__ import annotations

import math

import numpy as np

from ..machine.runlog import RunLog


def quat_z_axis(q: np.ndarray) -> np.ndarray:
    """Body z axis in the world for quaternions (T, 4) w x y z."""
    w, x, y, z = q.T
    return np.stack([2 * (x * z + y * w), 2 * (y * z - x * w), 1 - 2 * (x * x + y * y)], axis=1)


def torso_tilt_deg(log: RunLog) -> np.ndarray:
    """Pelvis tilt from the gravity vertical (deg)."""
    zb = quat_z_axis(log["base_quat"])
    g = log["gravity"]
    up = -g / np.linalg.norm(g, axis=1, keepdims=True)
    return np.degrees(np.arccos(np.clip(np.sum(zb * up, axis=1), -1, 1)))


def platform_tilt_deg(log: RunLog) -> np.ndarray:
    """Plate angle from the gravity vector in the plate frame (deg)."""
    g = log["gravity"]
    return np.degrees(np.arccos(np.clip(-g[:, 2] / np.linalg.norm(g, axis=1), -1, 1)))


def push_force_n(log: RunLog) -> np.ndarray:
    return np.linalg.norm(log["ext_force"], axis=1)


def foot_slip_m(log: RunLog, t_ref: float | None = None) -> np.ndarray:
    """Largest in-plane displacement of either sole from its position at ``t_ref`` (default: first sample)."""
    fp = log["foot_pos"]
    i0 = 0 if t_ref is None else int(np.searchsorted(log.t, t_ref))
    d = fp - fp[i0]
    return np.maximum(np.hypot(d[:, 0], d[:, 1]), np.hypot(d[:, 3], d[:, 4]))


def pelvis_height_m(log: RunLog) -> np.ndarray:
    """Pelvis height above the mid-point of the soles, measured along -gravity (valid on a tilted plate)."""
    g = log["gravity"]
    up = -g / np.linalg.norm(g, axis=1, keepdims=True)
    fp = log["foot_pos"]
    mid = 0.5 * (fp[:, :3] + fp[:, 3:])
    return np.sum((log["base_pos"] - mid) * up, axis=1)


def first_failure(log: RunLog, t_start: float = 0.0, tilt_deg: float = 20.0, height_drop_m: float = 0.10,
                  slip_m: float = 0.02, lift_n: float = 5.0, lift_s: float = 0.05) -> dict:
    """First time (>= t_start) the robot stops standing still on both feet, with the reason:
    torso tilt from vertical > tilt_deg, pelvis drop > height_drop_m, a sole slipping / rolling > slip_m from its
    t_start position, or a foot unloaded below lift_n N for longer than lift_s (a step or a lift-off)."""
    t = log.t
    i0 = int(np.searchsorted(t, t_start))
    h = pelvis_height_m(log)
    cands = []
    tilt = torso_tilt_deg(log)
    for name, cond in (("tilt", tilt > tilt_deg), ("height", h < h[i0] - height_drop_m),
                       ("slip", foot_slip_m(log, t[i0]) > slip_m)):
        idx = np.flatnonzero(cond[i0:])
        if len(idx):
            cands.append((t[i0 + idx[0]], name))
    low = (log["foot_force"] < lift_n).any(axis=1)
    run = 0.0
    for k in range(i0 + 1, len(t)):
        run = run + (t[k] - t[k - 1]) if low[k] else 0.0
        if run > lift_s:
            cands.append((t[k] - run, "foot lift"))
            break
    for e in log.events:
        if e["kind"] == "abort" and e["t"] >= t_start:
            cands.append((e["t"], "fall (run aborted)"))
    if not cands:
        return {"t": None, "reason": None}
    tf, why = min(cands)
    return {"t": float(tf), "reason": why}


def value_held(log: RunLog, series: np.ndarray, t_fail: float | None, hold_s: float) -> float:
    """Largest value of a slowly ramped input that the robot held for ``hold_s`` before failing: the value at
    t_fail - hold_s (or at the end of the log when it never failed)."""
    t_end = log.t[-1] if t_fail is None else t_fail - hold_s
    i = int(np.clip(np.searchsorted(log.t, t_end), 0, len(log.t) - 1))
    return float(series[i])


def demand(log: RunLog, t0: float | None = None, t1: float | None = None) -> dict:
    """Per-motor and per-joint torque demand over [t0, t1]: max |cmd|, RMS |cmd|, and the fraction of samples where
    a motor delivered less than asked (saturation)."""
    w = log.window(t0, t1)
    if len(w.t) == 0:
        return {}
    mc, md = w["motor_tau_cmd"], w["motor_tau"]
    sat = np.abs(mc) - np.abs(md) > 1e-6
    return {"motor_max": np.abs(mc).max(0), "motor_rms": np.sqrt((mc ** 2).mean(0)), "motor_sat_frac": sat.mean(0),
            "joint_max": np.abs(w["tau_cmd"]).max(0), "motor_names": log.columns.get("motor_tau_cmd"),
            "joint_names": log.columns.get("tau_cmd"), "bus_power_max_w": float(np.max(w["bus_power"])),
            "bus_current_max_a": float(np.max(np.abs(w["bus_current"])))}


def stats_ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))
