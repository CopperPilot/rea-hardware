"""Rider and powertrain-in-the-loop controllers.

* ``Path``           polyline path with arc length and a progress-tracking closest-point search
* ``PreviewFollower`` curvature preview + lateral/heading feedback -> commanded curvature (default)
* ``PurePursuit``    geometric pure-pursuit alternative
* ``RollSteer``      roll-angle controller (PID on roll -> steer-angle target -> steer torque)
* ``SpeedPI``        PI speed loop -> drive / brake request
* ``Motor``          16 N m x 10:1, 4.7 kW power limit, regen, torque-rate limit
* ``Rider``          glue: measurements from the state -> ``Inputs`` for the vehicle each 1 ms step
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..dynamics.multibody import IX, NQ, Inputs


class Path:
    def __init__(self, pts):
        pts = np.asarray(pts, float)
        keep = np.concatenate([[True], np.hypot(*np.diff(pts, axis=0).T) > 1e-9])
        self.pts = pts[keep]  # drop repeated points (segment joins)
        d = np.diff(self.pts, axis=0)
        seg = np.hypot(d[:, 0], d[:, 1])
        self.s = np.concatenate([[0.0], np.cumsum(seg)])
        self.length = float(self.s[-1])
        self._i = 0
        th = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
        self.heading = np.concatenate([th, th[-1:]])
        k = np.gradient(self.heading, self.s)
        n = max(1, int(round(0.3 / max(np.median(seg), 1e-6))))
        self.kappa = np.convolve(k, np.ones(n) / n, mode="same")  # light smoothing over ~0.3 m

    def at(self, arr, s):
        return float(np.interp(min(max(s, 0.0), self.length), self.s, arr))

    def closest(self, p, window=(30, 400)):
        lo = max(0, self._i - window[0])
        hi = min(len(self.pts), self._i + window[1])
        seg = self.pts[lo:hi]
        k = int(np.argmin(np.sum((seg - p) ** 2, axis=1)))
        self._i = lo + k
        return self._i

    def point_at(self, s):
        s = min(max(s, 0.0), self.length)
        i = int(np.searchsorted(self.s, s)) - 1
        i = min(max(i, 0), len(self.pts) - 2)
        a = (s - self.s[i]) / max(self.s[i + 1] - self.s[i], 1e-12)
        return self.pts[i] * (1 - a) + self.pts[i + 1] * a

    def lateral_error(self, p):
        i = self.closest(p)
        j = min(i + 1, len(self.pts) - 1)
        i0 = j - 1
        t = self.pts[j] - self.pts[i0]
        t = t / max(np.hypot(*t), 1e-12)
        d = p - self.pts[i0]
        return float(t[0] * d[1] - t[1] * d[0])  # + = left of the path


def line(p0, p1, ds=0.05):
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    n = max(2, int(np.ceil(np.hypot(*(p1 - p0)) / ds)) + 1)
    return p0 + np.linspace(0, 1, n)[:, None] * (p1 - p0)


def arc(centre, radius, a0, a1, ds=0.05):
    n = max(2, int(np.ceil(abs(a1 - a0) * radius / ds)) + 1)
    a = np.linspace(a0, a1, n)
    return np.column_stack([centre[0] + radius * np.cos(a), centre[1] + radius * np.sin(a)])


@dataclass
class PurePursuit:
    path: Path
    lookahead_time: float = 2.0
    lookahead_min: float = 4.0
    ki_lat: float = 0.0  # optional integral of lateral error [1/(m^2 s)] (off: it costs phase margin)
    _int: float = 0.0

    def curvature(self, p, yaw, v, dt=0.0):
        i = self.path.closest(p)
        e = self.path.lateral_error(p)
        self._int = float(np.clip(self._int + e * dt, -4.0, 4.0))
        Ld = max(self.lookahead_min, self.lookahead_time * v)
        tgt = self.path.point_at(self.path.s[i] + Ld)
        d = tgt - p
        alpha = math.atan2(d[1], d[0]) - yaw
        alpha = (alpha + math.pi) % (2 * math.pi) - math.pi
        L = max(math.hypot(*d), 1e-6)
        return 2.0 * math.sin(alpha) / L - self.ki_lat * self._int, i


@dataclass
class PreviewFollower:
    """Curvature preview + lateral / heading error feedback (a driver-model path follower).

    kappa_cmd = kappa_path(s + v T_preview) - (w^2 / v^2) e_lat - (2 zeta w / v) e_heading
    so that small lateral errors obey e'' + 2 zeta w e' + w^2 e = 0 (since y'' = v^2 kappa).  The preview time
    covers the roll-loop lag: the rider starts leaning before the curvature changes under the wheels."""

    path: Path
    preview_time: float = 0.8
    omega: float = 0.7
    zeta: float = 0.9

    def curvature(self, p, yaw, v, dt=0.0):
        i = self.path.closest(p)
        e = self.path.lateral_error(p)
        s = self.path.s[i]
        vv = max(v, 2.0)
        kff = self.path.at(self.path.kappa, s + v * self.preview_time)
        eh = yaw - self.path.heading[i]
        eh = (eh + math.pi) % (2 * math.pi) - math.pi
        return kff - (self.omega / vv) ** 2 * e - 2 * self.zeta * self.omega / vv * eh, i


@dataclass
class RollSteer:
    """Roll -> steer.  Inverts the inverted-pendulum roll dynamics phi'' = (g/h) phi + v^2/(h L) delta to place
    the roll error poles at omega with damping zeta, then tracks the steer target with a PD steer torque."""

    wheelbase: float
    h: float = 0.75
    omega: float = 6.0  # roll-error bandwidth at and below 10 m/s, rising to omega_hi at 20 m/s
    omega_hi: float = 8.5
    zeta: float = 1.2  # [decided 11 Nov] raised from 1.0 to 1.2 for figure-8 roll-reversal damping
    ki: float = 0.0  # optional integral on roll error (scaled by L / v^2); off: the path loop removes offsets
    k_steer: float = 220.0
    c_steer: float = 6.0
    max_steer: float = math.radians(35)
    cos_comp: bool = True
    g: float = 9.81
    # neuromuscular lag of the rider's steer command (first order). Phase 1b: without it the roll loop (gain
    # L / v^2, large at 10 km/h) feeds the 15 Hz wobble mode of the rev-6 compliant frame back through the bars and
    # the model rider holds a +-40 N m limit cycle no human arm could produce. 0.05 s (~3 Hz) is ASSUMED, at the
    # fast end of the 0.1-0.2 s neuromuscular lags of human-operator models (McRuer & Krendel 1974).
    tau_cmd: float = 0.05
    _int: float = 0.0
    _dref: float | None = None

    def torque(self, phi, phid, phi_ref, phid_ref, kappa, delta, deltad, v, dt):
        vv = max(v, 1.5)
        e = phi - phi_ref
        ed = phid - phid_ref
        self._int = float(np.clip(self._int + e * dt, -0.5, 0.5))
        L = self.wheelbase
        om = self.omega + (self.omega_hi - self.omega) * float(np.clip((v - 10.0) / 10.0, 0.0, 1.0))
        dff = L * kappa
        dfb = -(L / vv**2) * ((self.g + self.h * om**2) * e + 2 * self.zeta * om * self.h * ed)
        if self.cos_comp:  # steer authority over roll falls with cos(lean)
            dfb /= max(math.cos(phi), 0.5)
        dref = float(np.clip(dff + dfb - self.ki * (L / vv**2) * self._int, -self.max_steer, self.max_steer))
        if self.tau_cmd > 0:
            if self._dref is None:
                self._dref = dref
            self._dref += min(dt / self.tau_cmd, 1.0) * (dref - self._dref)
            dref = self._dref
        return self.k_steer * (dref - delta) - self.c_steer * deltad, dref


@dataclass
class SpeedPI:
    kp: float = 900.0  # N per m/s
    ki: float = 300.0
    _int: float = 0.0

    def force(self, v_ref, v, dt, f_max, f_min):
        e = v_ref - v
        f = self.kp * e + self.ki * self._int
        if f_min < f < f_max:  # anti-windup
            self._int += e * dt
        return float(np.clip(f, f_min, f_max))


@dataclass
class Motor:
    peak_torque: float = 22.0
    peak_power: float = 4700.0
    max_rpm: float = 8000.0
    regen_torque: float = 8.0
    regen_power: float = 2000.0
    torque_rate: float = 200.0
    _T: float = 0.0

    @classmethod
    def from_params(cls, prm: dict):
        keys = ("peak_torque", "peak_power", "max_rpm", "regen_torque", "regen_power", "torque_rate")
        return cls(**{k: float(prm[k]) for k in keys if k in prm})

    def limits(self, w_motor):
        w = abs(w_motor)
        wmax = self.max_rpm * 2 * math.pi / 60
        tmax = min(self.peak_torque, self.peak_power / max(w, 1e-3))
        if w > wmax:
            tmax = max(0.0, tmax * (1 - (w - wmax) / (0.05 * wmax)))
        tmin = -min(self.regen_torque, self.regen_power / max(w, 1e-3)) if w > 20 else 0.0
        return tmax, tmin

    def step(self, T_req, w_motor, dt):
        tmax, tmin = self.limits(w_motor)
        T = float(np.clip(T_req, tmin, tmax))
        dT = float(np.clip(T - self._T, -self.torque_rate * dt, self.torque_rate * dt))
        self._T += dT
        self._T = float(np.clip(self._T, tmin, tmax))
        return self._T


@dataclass
class Rider:
    model: object
    path: Path
    v_ref: object  # float or callable(t, s) -> m/s
    throttle_only: bool = False  # D1: full throttle, no speed loop
    feet_speed: tuple = (1.0, 2.5)  # feet down below the first speed, fully up above the second
    phi_rate: float = 0.8  # rider lean-rate limit on the roll reference [rad/s] (~46 deg/s)
    follower: str = "preview"  # "preview" (curvature preview + error feedback) or "pure_pursuit"
    max_lean: float = 0.59  # rider never asks for more kinematic lean (33.8 deg; ~35.5 deg with the tyre-width term)
    phid_ff: float = 0.0  # feed-forward of the roll-reference rate (off: it removes roll damping in transitions)
    # active upper-body lean (needs the multibody rider DOF): the rider leans his trunk into the turn by this
    # fraction of the bike's lean ("lean-in"; 0 = "lean with", the default; events use 0.25), through a lag
    lean_in: float = 0.0
    lean_tau: float = 0.20  # [s] first-order lag of the lean command (~ voluntary trunk reaction time)
    log: dict = field(default_factory=dict)

    def __post_init__(self):
        m = self.model
        self.pp = PreviewFollower(self.path) if self.follower == "preview" else PurePursuit(self.path)
        self.roll = RollSteer(wheelbase=m.raw["geometry"]["wheelbase"])
        self.spd = SpeedPI()
        self.motor = Motor.from_params(m.raw["motor"])
        self.G = m.raw["motor"]["gear_ratio"]
        self.eta = m.raw["motor"].get("gear_efficiency", 1.0)
        self.Rr = m.raw["wheels"]["rear"]["radius"]
        self.br = m.raw["brakes"]
        self.g = m.g
        # whole-vehicle CoM height and mean crown radius for the tyre-width lean correction
        self.h_cg = float((m.mass[:, None] * m.com_ref).sum(0)[2] / m.mass.sum()) - 0.03
        self.rho = 0.5 * (m.raw["wheels"]["front"]["crown_radius"] + m.raw["wheels"]["rear"]["crown_radius"])
        self._phi0 = 0.0
        self.progress = 0.0
        # lean-in moves the system CoM inboard: the bike itself needs less lean, by 1 / (1 + lean_in * w),
        # w = (upper-body mass x its CoM height) / (total mass x CoM height)
        rider = m.raw.get("bodies", {}).get("rider", {})
        m_tot = float(m.mass.sum())
        m_up = 0.491 * float(rider.get("mass", 0.0))  # de Leva upper-body fraction (dynamics/occupant.py)
        h_up = float(m.hardpoints["seat"][2]) + 0.33
        self._w_lean = m_up * h_up / (m_tot * (self.h_cg + 0.03)) if m_up > 0 else 0.0
        self._lean_cmd = 0.0
        # lateral CoM offset (phase 1b: the motor + gear case sit on the left, kerb CoM y ~ +30 mm): a rider holds
        # the line by riding with the small static lean that puts the CoM over the contact line; without this trim
        # the model rider (no integral on roll) drifts sideways ~1 m in 5 s on a straight
        y_c = float((m.mass * m.com_ref[:, 1]).sum() / m.mass.sum())
        self._phi_trim = self.TRIM_SIGN * math.atan2(y_c, self.h_cg + 0.03) if self.com_trim else 0.0

    com_trim = True
    TRIM_SIGN = 1.0

    def __call__(self, t, x, dt):
        q, u = x[:NQ], x[NQ:2 * NQ]
        yaw, phi = q[IX["yaw"]], q[IX["roll"]]
        vx, vy = u[IX["x"]], u[IX["y"]]
        v = math.hypot(vx, vy)
        # reference point: chassis origin (ground under the rear axle at the reference)
        p = np.array([q[IX["x"]], q[IX["y"]]])
        kappa, i = self.pp.curvature(p, yaw, v, dt)
        self.progress = float(self.path.s[i])
        # kinematic lean for the commanded curvature (+ = lean left here), rate-limited like a rider would
        phi0 = float(np.clip(math.atan(v * v * kappa / self.g), -self.max_lean, self.max_lean))
        phi0 = self._phi0 + float(np.clip(phi0 - self._phi0, -self.phi_rate * dt, self.phi_rate * dt))
        phid_ref = -(phi0 - self._phi0) / dt
        self._phi0 = phi0
        # round-crown tyres: the contact moves sideways by rho sin(phi), so the bike leans further
        phi_ref = -(phi0 + math.asin(self.rho * math.sin(phi0) / (self.h_cg - self.rho)))
        phi_ref /= 1.0 + self.lean_in * self._w_lean
        phi_ref += self._phi_trim * min(1.0, t / 1.5)  # eased in: runs start from the upright equilibrium
        a = min(dt / max(self.lean_tau, dt), 1.0)
        self._lean_cmd += a * (self.lean_in * phi_ref - self._lean_cmd)
        # steer feed-forward follows the lean the bike is asked to hold, not the raw path curvature (steering
        # into a curve before leaning would throw the bike outward)
        kappa_ff = self.g * math.tan(phi0) / max(v * v, 1.0)
        Ts, dref = self.roll.torque(phi, u[IX["roll"]], phi_ref, self.phid_ff * phid_ref, kappa_ff,
                                    q[IX["steer"]], u[IX["steer"]], v, dt)
        lo, hi = self.feet_speed
        feet = float(np.clip((hi - v) / (hi - lo), 0.0, 1.0))
        w_motor = self.G * u[IX["spin_r"]]
        vr = self.v_ref(t, self.progress) if callable(self.v_ref) else float(self.v_ref)
        if self.throttle_only:
            slip = (self.Rr * float(u[IX["spin_r"]]) - vx) / max(v, 1.5)
            tc = float(np.clip(1.0 - (slip - 0.055) / 0.030, 0.15, 1.0))
            T_req = self.motor.peak_torque * tc
            bf = brr = 0.0
        else:
            tmax, tmin = self.motor.limits(w_motor)
            f_max = tmax * self.G * self.eta / self.Rr
            f_min = -(self.br["front_max_torque"] + self.br["rear_max_torque"]) / self.Rr
            F = self.spd.force(vr, v, dt, f_max, f_min)
            T_req = F * self.Rr / (self.G * self.eta)
            regen_F = tmin * self.G / self.Rr
            bf = brr = 0.0
            if F < regen_F:  # more braking than regen can give: CBS split on the friction brakes
                Fb = regen_F - F
                Tb = Fb * self.Rr
                bf, brr = 0.6 * Tb, 0.4 * Tb
        Tm = self.motor.step(T_req, w_motor, dt)
        self.log = {"phi_ref": phi_ref, "steer_ref": dref, "kappa_cmd": kappa, "v_ref": vr, "feet": feet,
                    "T_motor": Tm, "w_motor": w_motor, "steer_torque": Ts, "brake_f": bf, "brake_r": brr,
                    "lean_cmd": self._lean_cmd}
        return Inputs(steer_torque=Ts, motor_torque=Tm, brake_front=bf, brake_rear=brr, feet=feet,
                      lean_cmd=self._lean_cmd)
