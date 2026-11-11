"""Shared event machinery: fixed-step simulation loop, channel recorder, HDF5 replay and metrics.json."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np

from ..dynamics.codegen import ALL_BODIES
from ..dynamics.multibody import IB, IX, NQ, Vehicle, rk4_step
from ..dynamics.occupant import Occupant

from ..paths import RUNS

DEFAULT_OUT = RUNS / "dynamics"  # phase 1b (rev-6 EL frame); phase 1 runs stay in mushak-phase1/dynamics


def helmet_point(veh: Vehicle) -> np.ndarray:
    """Helmet accelerometer location (rider head CoM) in chassis coordinates at the reference posture."""
    occ = veh.occupant or Occupant()
    lm = occ.trunk_landmarks(veh.hip, occ.trunk_axis())
    return lm["VERT"] - 0.5 * occ.seg["head"]["L"] * occ.trunk_axis()


def _quat(R):
    """Rotation matrix -> quaternion (w, x, y, z)."""
    tr = R[0, 0] + R[1, 1] + R[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return np.array([0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s])
    i = int(np.argmax([R[0, 0], R[1, 1], R[2, 2]]))
    if i == 0:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        return np.array([(R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s])
    if i == 1:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        return np.array([(R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s])
    s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
    return np.array([(R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s])


def quat_to_R(qw):
    w, x, y, z = qw
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


class Recorder:
    def __init__(self, veh: Vehicle):
        self.veh = veh
        self.t = []
        self.ch: dict[str, list] = {}
        self.pos = {b: [] for b in ALL_BODIES}
        self.quat = {b: [] for b in ALL_BODIES}
        m = veh.m
        # sensors: seat accelerometer (chassis, at the seat H-point) and helmet accelerometer (rider head CoM)
        self.seat_rel = m.hardpoints["seat"] - veh.com_ref[IB["chassis"]]
        self.helmet_rel = helmet_point(veh) - veh.com_ref[IB["rider"]]
        self.arm = m.raw.get("suspension", {}).get("rear", {}).get("arm", 0.0)
        self.mr = m.raw.get("suspension", {}).get("rear", {}).get("motion_ratio", 1.0)

    @staticmethod
    def _point_acc(b, rel_body, R, Jv, av, Jw, aw, u, ud):
        Rb = R[b]
        w = Rb @ (Jw[b] @ u)
        al = Rb @ (Jw[b] @ ud + aw[b])
        rr = Rb @ rel_body
        return Jv[b] @ ud + av[b] + np.cross(al, rr) + np.cross(w, np.cross(w, rr))

    def add(self, t, x, inp, rider_log):
        out = {}
        self.veh.deriv(x, inp, out)
        q, u = x[:NQ], x[NQ:2 * NQ]
        r, R, Jv, av, Jw, aw = self.veh.kinematics(q, u)
        ud = out["ud"]
        c = IB["chassis"]
        Rc = R[c]
        w = Rc @ (Jw[c] @ u)
        al = Rc @ (Jw[c] @ ud + aw[c])
        rs = Rc @ self.seat_rel
        a_seat = Jv[c] @ ud + av[c] + np.cross(al, rs) + np.cross(w, np.cross(w, rs))
        a_cg = Jv[c] @ ud + av[c]
        a_helmet = self._point_acc(IB["rider"], self.helmet_rel, R, Jv, av, Jw, aw, u, ud)
        com = (self.veh.mass[:, None] * r).sum(0) / self.veh.mass.sum()
        v = math.hypot(u[IX["x"]], u[IX["y"]])
        rec = {
            "speed": v, "x": q[IX["x"]], "y": q[IX["y"]], "z": q[IX["z"]],
            "yaw": q[IX["yaw"]], "roll": q[IX["roll"]], "pitch": q[IX["pitch"]], "steer": q[IX["steer"]],
            "roll_rate": u[IX["roll"]], "yaw_rate": u[IX["yaw"]], "steer_rate": u[IX["steer"]],
            "fork_travel": q[IX["fork"]], "rear_travel": self.veh.rear_wheel_travel(q[IX["swing"]]),
            "shock_travel": (self.veh.shock_state(q[IX["swing"]])[0] if self.veh.shock is not None
                             else self.mr * self.arm * q[IX["swing"]]),
            "frame_twist": q[IX["twist"]], "frame_bend": q[IX["bend"]],
            "frame_twist_moment": self.veh.fk[0] * q[IX["twist"]], "frame_bend_moment": self.veh.fk[1] * q[IX["bend"]],
            "spin_rate_f": u[IX["spin_f"]], "spin_rate_r": u[IX["spin_r"]],
            "seat_az": a_seat[2], "seat_ax": a_seat[0], "seat_ay": a_seat[1],
            "ax_cg": a_cg[0], "ay_cg": a_cg[1],
            "wheel_torque": out["Tw"],
            "front_P_x": out["front_P"][0], "front_P_y": out["front_P"][1],
            "rear_P_x": out["rear_P"][0], "rear_P_y": out["rear_P"][1],
            "front_P_z": out["front_P"][2], "rear_P_z": out["rear_P"][2],
            "rider_lean": q[IX["lean"]], "rider_hunch": q[IX["hunch"]],
            "rider_lean_rate": u[IX["lean"]], "rider_hunch_rate": u[IX["hunch"]],
            "helmet_ax": a_helmet[0], "helmet_ay": a_helmet[1], "helmet_az": a_helmet[2],
            "com_x": com[0], "com_y": com[1], "com_z": com[2],
        }
        for w in ("front", "rear"):
            F = out[f"{w}_Fw"]
            rec[f"{w}_Fw_x"], rec[f"{w}_Fw_y"], rec[f"{w}_Fw_z"] = F
        for k, val in out.items():
            if k.startswith(("front_", "rear_")) and np.ndim(val) == 0:
                rec[k] = float(val)
        rec.update({"in_" + k: float(vv) for k, vv in rider_log.items()})
        self.t.append(t)
        for k, val in rec.items():
            self.ch.setdefault(k, []).append(float(val))
        for b in ALL_BODIES:
            i = IB[b]
            self.pos[b].append(r[i].copy())
            self.quat[b].append(_quat(R[i]))

    def arrays(self):
        return np.array(self.t), {k: np.array(v) for k, v in self.ch.items()}


def simulate(veh: Vehicle, rider, x0, t_end, dt=1e-3, record_every=2, stop=None, progress=None):
    """Fixed-step RK4 at 1/dt with the rider updated every step (zero-order hold)."""
    rec = Recorder(veh)
    x = x0.copy()
    n = int(round(t_end / dt))
    t0 = time.time()
    status = "completed"
    for k in range(n + 1):
        t = k * dt
        inp = rider(t, x, dt)
        if k % record_every == 0:
            rec.add(t, x, inp, rider.log)
        if stop is not None:
            st = stop(t, x, rider)
            if st:
                status = st
                rec.add(t, x, inp, rider.log)
                break
        if not np.all(np.isfinite(x)) or abs(x[IX["roll"]]) > math.radians(70):
            status = "fell"
            break
        x = rk4_step(veh, x, inp, dt)
        if progress and k % 2000 == 0:
            progress(t, x)
    wall = time.time() - t0
    return rec, x, status, wall


def write_replay(path: Path, rec: Recorder, event: str, scene: dict, model, variant: dict | None = None):
    """HDF5 replay.  Body poses are CoM position + quaternion; ``com_ref`` gives each body's CoM in chassis
    coordinates at the reference configuration, so geometry drawn there maps to world as r + R (X - com_ref)."""
    import h5py
    import yaml

    veh = rec.veh
    path.parent.mkdir(parents=True, exist_ok=True)
    t, ch = rec.arrays()
    with h5py.File(path, "w") as f:
        f.attrs["event"] = event
        f.attrs["scene"] = json.dumps(scene)
        f.attrs["variant"] = json.dumps(variant or {})
        f.attrs["model_yaml"] = yaml.safe_dump(model.raw, sort_keys=False)
        f.attrs["body_names"] = json.dumps(ALL_BODIES)
        f.attrs["com_ref"] = json.dumps({b: veh.com_ref[IB[b]].tolist() for b in ALL_BODIES})
        f.attrs["hardpoints"] = json.dumps({k: np.asarray(v).tolist() for k, v in model.hardpoints.items()})
        f.attrs["frame_compliance"] = json.dumps({"enabled": veh.frame_compliance, "K": veh.fk.tolist(),
                                                  "c": veh.fc.tolist()})
        f.attrs["rider"] = json.dumps({"hip": veh.hip.tolist(), "mass": float(veh.mass[IB["rider"]]),
                                       "rider_dof": veh.rider_dof, "helmet": helmet_point(veh).tolist(),
                                       "total_mass": veh.total_mass})
        f.create_dataset("time", data=t)
        g = f.create_group("bodies")
        for b in ALL_BODIES:
            gb = g.create_group(b)
            gb.create_dataset("pos", data=np.array(rec.pos[b]), compression="gzip")
            gb.create_dataset("quat", data=np.array(rec.quat[b]), compression="gzip")
        gc = f.create_group("channels")
        for k, v in ch.items():
            gc.create_dataset(k, data=v, compression="gzip")
    return path


def write_metrics(path: Path, metrics: dict):
    path.parent.mkdir(parents=True, exist_ok=True)

    def conv(o):
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
        if isinstance(o, (np.bool_,)):
            return bool(o)
        raise TypeError(type(o))

    path.write_text(json.dumps(metrics, indent=2, default=conv))
    return path


def first_time(t, cond):
    idx = np.flatnonzero(cond)
    return float(t[idx[0]]) if len(idx) else None


def longest_run(t, cond):
    """Longest contiguous duration where cond is true."""
    best, start = 0.0, None
    for i, c in enumerate(cond):
        if c and start is None:
            start = t[i]
        if (not c or i == len(cond) - 1) and start is not None:
            best = max(best, (t[i] if not c else t[i]) - start)
            start = None
    return best


def iso2631_wk(a, fs):
    """ISO 2631-1:1997 Wk frequency weighting (vertical, seated) applied to acceleration a [m/s^2]."""
    from scipy import signal

    def w(f):
        return 2 * math.pi * f

    w1, w2, w3, w4, w5, w6 = w(0.4), w(100.0), w(12.5), w(12.5), w(2.37), w(3.35)
    Q4, Q5, Q6 = 0.63, 0.91, 0.91
    hp = ([1, 0, 0], [1, math.sqrt(2) * w1, w1**2])
    lp = ([w2**2], [1, math.sqrt(2) * w2, w2**2])
    at = ([1 / w3, 1], [1 / w4**2, 1 / (Q4 * w4), 1])
    us = ([(1 / w5**2) * (w5 / w6) ** 2, (1 / (Q5 * w5)) * (w5 / w6) ** 2, (w5 / w6) ** 2],
          [1 / w6**2, 1 / (Q6 * w6), 1])
    y = np.asarray(a, float)
    for b, aa in (hp, lp, at, us):
        bz, az = signal.bilinear(b, aa, fs)
        y = signal.lfilter(bz, az, y)
    return y
