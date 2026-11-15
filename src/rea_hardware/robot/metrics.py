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


# ---------------------------------------------------------------------------------------------- Tier 1 (dynamic)
def smooth(x: np.ndarray, t: np.ndarray, window_s: float) -> np.ndarray:
    """Centred moving average over ``window_s`` (uniform sampling assumed)."""
    if len(t) < 2:
        return np.asarray(x, float)
    n = max(1, int(round(window_s / float(np.median(np.diff(t))))))
    k = np.ones(n) / n
    if np.ndim(x) == 1:
        return np.convolve(x, k, mode="same")
    return np.stack([np.convolve(x[:, i], k, mode="same") for i in range(x.shape[1])], 1)


def yaw_deg(log: RunLog) -> np.ndarray:
    w, x, y, z = log["base_quat"].T
    return np.degrees(np.unwrap(np.arctan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))))


def heading_speed(log: RunLog, window_s: float = 0.5) -> np.ndarray:
    """Forward speed of the pelvis along its own heading, averaged over ``window_s`` (one or two steps)."""
    yaw = np.radians(yaw_deg(log))
    v = log["base_linvel"]
    fwd = v[:, 0] * np.cos(yaw) + v[:, 1] * np.sin(yaw)
    return smooth(fwd, log.t, window_s)


def fell(log: RunLog, tilt_deg: float = 45.0, min_height_m: float = 0.40) -> float | None:
    """Time of a fall (run aborted, torso tilt > tilt_deg or pelvis below min_height_m), else None."""
    for e in log.events:
        if e["kind"] == "abort":
            return float(e["t"])
    bad = (torso_tilt_deg(log) > tilt_deg) | (log["base_pos"][:, 2] < min_height_m)
    idx = np.flatnonzero(bad)
    return float(log.t[idx[0]]) if len(idx) else None


def stance_slip_m(log: RunLog, load_n: float = 50.0) -> float:
    """Total horizontal travel of the soles while loaded (> load_n): foot slip summed over the run."""
    fp = log["foot_pos"]
    ff = log["foot_force"]
    tot = 0.0
    for k, cols in ((0, slice(0, 2)), (1, slice(3, 5))):
        d = np.linalg.norm(np.diff(fp[:, cols], axis=0), axis=1)
        loaded = (ff[1:, k] > load_n) & (ff[:-1, k] > load_n)
        tot += float(np.sum(d[loaded]))
    return tot


def path_length_m(log: RunLog, window_s: float = 0.8) -> float:
    """Horizontal path length of the pelvis, smoothed over ``window_s`` (about two steps) so the step-to-step sway
    does not count as distance travelled."""
    p = log["base_pos"][:, :2]
    if len(p) < 3:
        return 0.0
    n = max(1, int(round(window_s / max(log.dt, 1e-9))))
    if len(p) > 2 * n:
        k = np.ones(n) / n
        p = np.stack([np.convolve(p[:, i], k, mode="valid") for i in range(2)], 1)
        # the valid part loses n/2 samples at each end: add the straight-line ends back
        head = np.linalg.norm(p[0] - log["base_pos"][0, :2])
        tail = np.linalg.norm(log["base_pos"][-1, :2] - p[-1])
        return float(np.sum(np.linalg.norm(np.diff(p, axis=0), axis=1)) + head + tail)
    return float(np.linalg.norm(p[-1] - p[0]))


def energy_j(log: RunLog, t0: float | None = None, t1: float | None = None) -> float:
    w = log.window(t0, t1)
    return float(np.trapezoid(w["bus_power"], w.t)) if len(w.t) > 1 else 0.0


def cost_of_transport(log: RunLog, mass_kg: float, t0: float, t1: float) -> dict:
    """Electrical cost of transport E_bus / (m g d) over [t0, t1] (d = horizontal pelvis travel), and the
    positive-mechanical-work version (actuator output only)."""
    w = log.window(t0, t1)
    if len(w.t) < 2:
        return {}
    d = path_length_m(w)
    e = float(np.trapezoid(w["bus_power"], w.t))
    pm = np.clip(w["motor_tau"] * w["motor_vel"], 0, None).sum(1)
    em = float(np.trapezoid(pm, w.t))
    T = float(w.t[-1] - w.t[0])
    mgd = mass_kg * 9.81 * max(d, 1e-6)
    return {"distance_m": d, "energy_j": e, "mean_bus_w": e / T, "mean_speed_m_s": d / T,
            "cot_electrical": e / mgd, "cot_mech_positive": em / mgd}


def motor_demand(log: RunLog, t0: float | None = None, t1: float | None = None) -> dict:
    """Per motor over [t0, t1]: peak and RMS torque demand, peak delivered, peak and RMS speed, saturation fraction,
    peak temperatures (first-order and two-node), and bus peaks. Arrays in motor order (log columns)."""
    w = log.window(t0, t1)
    if len(w.t) == 0:
        return {}
    mc, md, mv = w["motor_tau_cmd"], w["motor_tau"], w["motor_vel"]
    out = {"motor_names": log.columns.get("motor_tau_cmd"), "duration_s": float(w.t[-1] - w.t[0]),
           "tau_peak": np.abs(mc).max(0), "tau_rms": np.sqrt((mc ** 2).mean(0)),
           "tau_delivered_peak": np.abs(md).max(0), "vel_peak": np.abs(mv).max(0),
           "vel_rms": np.sqrt((mv ** 2).mean(0)), "sat_frac": (np.abs(mc) - np.abs(md) > 0.5).mean(0),
           "bus_current_peak_a": float(np.max(w["bus_current"])), "bus_current_min_a": float(np.min(w["bus_current"])),
           "bus_power_peak_w": float(np.max(w["bus_power"])), "bus_current_mean_a": float(np.mean(w["bus_current"]))}
    if "motor_temp" in w:
        out["temp_peak"] = w["motor_temp"].max(0)
    if "motor_temp_burst" in w:
        out["temp_burst_peak"] = w["motor_temp_burst"].max(0)
    if "motor_current" in w:
        out["current_peak"] = np.nan_to_num(w["motor_current"]).max(0)
    # longest stretch with the bus current above 100 A (fuse I^2 t, capacitor sizing)
    hi = w["bus_current"] > 100.0
    run, best = 0.0, 0.0
    dt = float(np.median(np.diff(w.t))) if len(w.t) > 1 else 0.0
    for h in hi:
        run = run + dt if h else 0.0
        best = max(best, run)
    out["bus_over_100a_s"] = best
    return out


def path_error_circle(log: RunLog, center: np.ndarray, radius: float, t0: float, t1: float) -> dict:
    """Radial tracking error of the pelvis path around a circle (RMS and max, m) and the mean yaw rate."""
    w = log.window(t0, t1)
    if len(w.t) < 2:
        return {}
    r = np.linalg.norm(w["base_pos"][:, :2] - np.asarray(center)[None], axis=1)
    e = r - radius
    yaw = np.radians(yaw_deg(w))
    return {"radial_err_rms_m": float(np.sqrt(np.mean(e ** 2))), "radial_err_max_m": float(np.max(np.abs(e))),
            "yaw_rate_mean": float((yaw[-1] - yaw[0]) / (w.t[-1] - w.t[0]))}
