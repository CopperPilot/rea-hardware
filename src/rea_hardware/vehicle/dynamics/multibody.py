"""Two-wheeler multibody model: Kane's equations from the generated kinematics + tyre / suspension forces.

State x = [q (15), u = dq/dt (15), slip states (4)]:
    q = x, y, z, yaw, roll, pitch, steer, fork, swing, spin_f, spin_r, lean, hunch, twist, bend  (codegen.Q_NAMES)
    slip states = kappa_f, alpha_f, kappa_r, alpha_r (relaxed longitudinal slip and tan(sideslip))

Sign conventions: x forward, y left, z up.  roll > 0 leans right, pitch > 0 is nose down, steer > 0 steers left,
fork / swing > 0 compress the suspension.  Wheel spins are relative to their carrier (fork, swingarm), so a
motor or brake torque between carrier and wheel is a generalized force on that one coordinate.

Rider upper body (phase 1).  The parameter model lumps the rider into the chassis.  Here the rider's upper body
(head, trunk above the pelvis, arms: 49 % of his mass, de Leva 1996, see occupant.py) is split off onto a 2-DOF
hip joint at the seat H-point: ``lean`` (relative roll, + right) and ``hunch`` (relative pitch, + forward).  The
split preserves the lumped chassis + rider mass, CoM and inertia exactly, so with both DOFs at zero the model is
the phase-0 model.  Each DOF has a passive spring-damper to the seat (trunk muscles / spine) whose neutral angle
the rider controller moves (``Inputs.lean_cmd`` / ``hunch_cmd``: active lean into corners); a constant posture
torque holds the hunch DOF against gravity at the reference posture.  ``rider_dof=False`` locks both (rigid
rider, as in phase 0).  An optional ``pillion`` body (rigid, on the chassis) is merged into the chassis here.

Frame compliance (phase 1).  ``twist`` and ``bend`` are lumped elastic hinges between the rear frame (chassis) and
the steering head, fitted to the frame FEM (dynamics/compliance.py).  ``frame_compliance=False`` locks them (rigid
frame); a parameter set without a ``frame_compliance`` section is always rigid (e.g. the Meijaard benchmark).

Rear suspension.  With ``suspension.rear.shock`` (eye positions from the frame, model/hardpoints.py) the shock
force acts along the real shock line: generalized force on ``swing`` = -F_shock(s, ds/dt) ds/dswing, so the
motion ratio and its progression come from the geometry.  Without it the phase-0 wheel-rate model is used.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ._kin_gen import BLOCK, NB, NQ, kin
from .codegen import ALL_BODIES, P_NAMES, Q_NAMES
from .occupant import Occupant, split_rider
from .road import FLAT, Road
from .tyre import MFTyre

IX = {n: i for i, n in enumerate(Q_NAMES)}
IB = {n: i for i, n in enumerate(ALL_BODIES)}
NX = 2 * NQ + 4
RIDER_Q = ("lean", "hunch")
FRAME_Q = ("twist", "bend")
# [ESTIMATE from open literature, see events/trunk_band.py] passive trunk stiffness / damping about the hip for a
# seated rider (upper body 36.8 kg, I about the hip ~4.8 kg m^2).  Roll: Sharp, Evangelou & Limebeer 2004 rider
# upper body 380 N m/rad, 34 N m s/rad (matched to Nishimi et al. 1985 tests), 760 N m/rad for a tense rider
# (Cossalter et al. 2006, quoted) -> 800 / 75, the tense end: a rider cornering at 0.65 g is braced, and with the
# relaxed 400 / 35 the D3 rider-model loop (rider/ controller, tuned on a stiff trunk) falls [open question].  Pitch:
# seated-occupant lumbar pitch fits 100-371 N m/rad, 12-100 N m s/rad (Desai, Papaioannou & Happee 2024; van Drunen
# et al. 2015) -> 350 / 90 (heavily damped, as measured).  Band used for D7: hunch 200-1200 N m/rad, 20-200 N m s/rad; lean 200-800,
# 15-75.  The phase-1 values (lean 1200 / 60, hunch 1500 / 80) had no source and sit above the literature range.
RIDER_DOF_DEFAULTS = {"lean_k": 800.0, "lean_c": 75.0, "hunch_k": 350.0, "hunch_c": 90.0, "lean_max_deg": 30.0}
RIDER_DOF_PHASE1 = {"lean_k": 1200.0, "lean_c": 60.0, "hunch_k": 1500.0, "hunch_c": 80.0, "lean_max_deg": 30.0}


def grip_points(hp: dict) -> tuple[np.ndarray, np.ndarray]:
    """Left and right grip centres (chassis coordinates, steer = 0) from the model hardpoints."""
    es = np.asarray(hp["steer_dir"], float)
    hb = np.asarray(hp["head_top"], float) + 0.10 * es + np.array([-0.05, 0.0, 0.0])
    return hb + np.array([0.0, 0.31, 0.0]), hb + np.array([0.0, -0.31, 0.0])


def _merge(m1, c1, I1, m2, c2, I2):
    m = m1 + m2
    c = (m1 * c1 + m2 * c2) / m

    def sh(mi, ci, Ii):
        d = ci - c
        return Ii + mi * (d @ d * np.eye(3) - np.outer(d, d))

    return m, c, sh(m1, c1, I1) + sh(m2, c2, I2)


@dataclass
class Inputs:
    steer_torque: float = 0.0  # rider torque on the handlebar about the steer axis [N m], + = steer left
    motor_torque: float = 0.0  # at the motor shaft [N m] (already limited by the motor model)
    brake_front: float = 0.0  # brake torque capacity [N m]
    brake_rear: float = 0.0
    feet: float = 0.0  # 0..1: rider's feet on the ground (roll support at walking speed / standstill)
    lean_cmd: float = 0.0  # rider's commanded upper-body lean relative to the seat [rad] (+ right)
    hunch_cmd: float = 0.0  # rider's commanded upper-body hunch relative to the seat [rad] (+ forward)


def _sat_damp(v, c, knee, ratio):
    """Piecewise-linear damper with a blow-off knee."""
    av = abs(v)
    if av <= knee:
        return c * v
    return math.copysign(c * knee + c * ratio * (av - knee), v)


def susp_force(s, sd, prm, topout_k, hard_k):
    """Force along the suspension coordinate (positive = extending, i.e. resisting compression)."""
    trav = prm["travel"]
    F = prm["preload"] + prm["rate"] * s + prm.get("rate2", 0.0) * s * max(s, 0.0)  # rate2: progressive spring
    c = prm["c_bump"] if sd > 0 else prm["c_rebound"]
    F += _sat_damp(sd, c, prm["v_knee"], prm["knee_ratio"])
    if s < 0:
        F += topout_k * s + 0.05 * math.sqrt(topout_k) * sd * 30  # stiff, damped topout stop
    gap0 = trav - prm["bumpstop_gap"]
    if s > gap0:
        d = s - gap0
        k1, k2 = prm["bumpstop_k"]
        F += k1 * d + k2 * d * d
    if s > trav:
        F += hard_k * (s - trav)
    return F


def _cross(a, b):
    return np.array([a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]])


class Vehicle:
    def __init__(self, model, road: Road | None = None, locked: tuple[str, ...] = (), rider_dof: bool | None = None,
                 frame_compliance: bool | None = None, frame_stiffness_scale: float = 1.0):
        self.m = model
        self.road = road or FLAT
        self.g = model.g
        raw = model.raw
        self._split_bodies(model, raw)
        if rider_dof is None:
            rider_dof = self.mass[IB["rider"]] > 0
        self.rider_dof = bool(rider_dof)
        fc = raw.get("frame_compliance") or {}
        if frame_compliance is None:
            frame_compliance = bool(fc.get("enabled", False))
        self.frame_compliance = bool(frame_compliance and fc.get("hinges"))
        locked = tuple(locked) + (() if self.rider_dof else RIDER_Q) + (() if self.frame_compliance else FRAME_Q)
        self.locked = sorted({IX[n] for n in locked})
        self.free = np.array([i for i in range(NQ) if i not in self.locked])
        self.tyre_f = MFTyre(raw["tyres"]["front"])
        self.tyre_r = MFTyre(raw["tyres"]["rear"])
        self.wf = raw["wheels"]["front"]
        self.wr = raw["wheels"]["rear"]
        self.sus = raw.get("suspension", {})
        self.steer = raw.get("steering", {"damping": 0.0, "lock_deg": 90, "lock_k": 0})
        self.motor = raw.get("motor", {"gear_ratio": 1.0, "gear_efficiency": 1.0})
        self.brakes = raw.get("brakes", {"omega_eps": 0.5})
        self.aero = raw.get("aero", {"CdA": 0.0, "rho": 1.2, "centre": [0, 0, 0]})
        com_c = self.com_ref[IB["chassis"]]
        self.aero_r = np.array(self.aero["centre"], float) - com_c
        self.road.prepare("front", self.wf["radius"])
        self.road.prepare("rear", self.wr["radius"])
        self.mg = np.outer(self.mass, np.array([0, 0, -self.g]))
        self._setup_frame(fc, frame_stiffness_scale)
        self._setup_shock()

    # ------------------------------------------------------------------ frame compliance / rear shock
    def _setup_frame(self, fc, scale):
        self.fk = np.zeros(2)
        self.fc = np.zeros(2)
        if not self.frame_compliance:
            return
        h = fc["hinges"]
        zeta = float(fc.get("damping_ratio", 0.02))
        q0 = np.zeros(NQ)
        _, _, Jv, _, Jw, _ = self.kinematics(q0, np.zeros(NQ))
        M = np.einsum("b,bki,bkj->ij", self.mass, Jv, Jv) + np.einsum("bki,bkl,blj->ij", Jw, self.I, Jw)
        for k, (name, key) in enumerate((("twist", "K_twist"), ("bend", "K_bend"))):
            K = float(h[key]) * scale
            self.fk[k] = K
            self.fc[k] = 2.0 * zeta * math.sqrt(K * M[IX[name], IX[name]])

    def _setup_shock(self):
        from ..model.hardpoints import ShockGeometry

        sr = self.sus.get("rear") or {}
        sh = sr.get("shock")
        self.shock = None
        if not sh or "top_eye" not in sh:
            return
        hp = self.m.hardpoints
        self.shock = ShockGeometry(hp["pivot"], np.asarray(sh["top_eye"], float), np.asarray(sh["lower_eye"], float),
                                   hp["rear_axle"])
        self.shock_prm = {"travel": sh["stroke"], "rate": sh["rate"], "rate2": sh.get("rate2", 0.0),
                          "preload": sh["preload"],
                          "c_bump": sh["c_bump"], "c_rebound": sh["c_rebound"], "v_knee": sh["v_knee"],
                          "knee_ratio": sh["knee_ratio"], "bumpstop_gap": sh["bumpstop_gap"],
                          "bumpstop_k": sh["bumpstop_k"]}
        self.shock_stops = (float(sh["topout_k"]), float(sh["hardstop_k"]))
        L_ext = float(sh.get("eye_to_eye", self.shock.L0))
        self.shock_s0 = L_ext - self.shock.L0  # compression at the reference (0 when the frame eyes sit at full length)

    def shock_state(self, swing: float, swing_rate: float = 0.0):
        """(shock compression s, ds/dt, ds/dswing) for a swing angle (rear shock model only)."""
        s, ds = self.shock.compression(swing)
        return s + self.shock_s0, ds * swing_rate, ds

    def rear_wheel_travel(self, swing: float) -> float:
        """Vertical axle rise relative to the chassis (m)."""
        if self.shock is not None:
            return self.shock.wheel_travel(swing)
        return self.sus.get("rear", {}).get("arm", 0.0) * swing

    # ------------------------------------------------------------------ rider upper body / pillion
    def _split_bodies(self, model, raw):
        """Mass, CoM, inertia and kinematic parameters for ALL_BODIES (model bodies + rider upper body)."""
        ic = IB["chassis"]
        mass = np.append(model.mass, 0.0)
        com = np.vstack([model.com_ref, np.zeros(3)])
        inertia = np.concatenate([model.inertia, np.zeros((1, 3, 3))])
        hp = model.hardpoints
        hip = np.asarray(hp["seat"], float).copy()
        hip[1] = 0.0
        rider = raw.get("bodies", {}).get("rider")
        self.occupant = None
        self.rprm = dict(RIDER_DOF_DEFAULTS, **raw.get("rider_dof", {}))
        if rider and float(rider.get("mass", 0.0)) > 0:
            occ = Occupant(mass=float(rider["mass"]))
            m_up, c_up, I_up = occ.upper_body(hip, grip_points(hp))
            m_r, c_r, I_r = split_rider(mass[ic], com[ic], inertia[ic], m_up, c_up, I_up)
            if np.linalg.eigvalsh(I_r).min() <= 0:
                raise ValueError("rider split leaves a non-positive chassis inertia; check the rider inertia")
            mass[ic], com[ic], inertia[ic] = m_r, c_r, I_r
            mass[IB["rider"]], com[IB["rider"]], inertia[IB["rider"]] = m_up, c_up, I_up
            self.occupant = occ
        else:
            com[IB["rider"]] = hip
        pil = raw.get("bodies", {}).get("pillion")
        if pil and float(pil.get("mass", 0.0)) > 0:
            mass[ic], com[ic], inertia[ic] = _merge(mass[ic], com[ic], inertia[ic], float(pil["mass"]),
                                                    np.asarray(pil["com"], float), np.asarray(pil["inertia"], float))
        self.mass, self.com_ref, self.I = mass, com, inertia
        self.hip = hip
        p = dict(zip(P_NAMES, model.p, strict=True))
        p["cc_x"], p["cc_y"], p["cc_z"] = com[ic]
        ub = com[IB["rider"]] - hip
        self.p = np.array(list(p.values()) + [hip[0], hip[2], ub[0], ub[2]], float)
        # posture torque that holds the upper body at hunch = 0 against gravity (CoM ahead of / behind the hip)
        self.hunch_t0 = -mass[IB["rider"]] * self.g * ub[0]

    @property
    def total_mass(self) -> float:
        return float(self.mass.sum())

    def com_total(self, q=None):
        """Whole-vehicle CoM (world) for configuration q (reference configuration if None)."""
        if q is None:
            return (self.mass[:, None] * self.com_ref).sum(0) / self.mass.sum()
        r = self.kinematics(q, np.zeros(NQ))[0]
        return (self.mass[:, None] * r).sum(0) / self.mass.sum()

    # ------------------------------------------------------------------ kinematics
    def kinematics(self, q, u):
        K = kin(q, u, self.p).reshape(NB, BLOCK)
        r = K[:, 0:3]
        R = K[:, 3:12].reshape(NB, 3, 3)
        Jv = K[:, 12:12 + 3 * NQ].reshape(NB, 3, NQ)
        o = 12 + 3 * NQ
        av = K[:, o:o + 3]
        Jw = K[:, o + 3:o + 3 + 3 * NQ].reshape(NB, 3, NQ)
        aw = K[:, o + 3 + 3 * NQ:o + 6 + 3 * NQ]
        return r, R, Jv, av, Jw, aw

    # ------------------------------------------------------------------ tyre contact
    def _contact(self, which, c, Rb, v_c, w_wheel, w_carrier, slip_k, slip_a, out):
        wheel = self.wf if which == "front" else self.wr
        tyre = self.tyre_f if which == "front" else self.tyre_r
        a = Rb[:, 1]
        w_eff, slope = self.road.effective(which, c[0])
        nb = math.sqrt(1 + slope * slope)
        n = np.array([-slope / nb, 0.0, 1.0 / nb])
        dn = n - np.dot(n, a) * a
        dn_norm = math.sqrt(dn @ dn)
        d = -dn / dn_norm
        rho = wheel["crown_radius"]
        P = c + (wheel["radius"] - rho) * d - rho * n
        rP = P - c
        # penetration of the effective road plane through (x_P, w(x_P))
        if self.road.features:
            w_eff, slope = self.road.effective(which, P[0])
        pen = (w_eff - P[2]) / nb
        v_carrier = v_c + _cross(w_carrier, rP)
        v_mat = v_c + _cross(w_wheel, rP)
        pen_d = -float(v_carrier @ n)
        Fz = 0.0
        if pen > 0:
            Fz = max(0.0, tyre.p["kz"] * pen + tyre.p["cz"] * pen_d)
        el = _cross(a, n)
        el /= math.sqrt(el @ el)
        et = _cross(n, el)
        Vx = float(v_carrier @ el)
        Vsx = float(v_mat @ el)
        Vsy = float(v_mat @ et)
        gamma = -math.asin(max(-1.0, min(1.0, float(a @ n))))
        kap = max(-1.0, min(1.0, slip_k))
        alp = math.atan(slip_a)
        Fx, Fy, Mz, Fyg = tyre.forces(Fz, kap, alp, gamma, Vx)
        # low-speed blend: below v_low the relaxed slips act as springs; add damping on the slip velocity
        vl = tyre.p["v_low"]
        if Fz > 0 and abs(Vx) < vl:
            b = 1.0 - abs(Vx) / vl
            meff = Fz / self.g
            cx = math.sqrt(tyre.p["Kx"] * Fz / tyre.p["sigma_k"] * meff)
            cy = math.sqrt(tyre.p["Ky"] * Fz / tyre.p["sigma_a"] * meff)
            Fx -= b * cx * Vsx
            Fy -= b * cy * Vsy
        F = Fx * el + Fy * et + Fz * n
        if out is not None:
            out[f"{which}_Fw"] = F  # world-frame contact force (for the renderer's force arrows)
            out[f"{which}_mu_use"] = math.hypot(Fx, Fy) / (max(tyre.p["mux"], tyre.p["muy"]) * Fz) if Fz > 0 else 0.0
        # rolling resistance is a moment about the axle (forward-shifted pressure), not a contact force
        Mrr = -tyre.p["fr"] * Fz * math.sqrt(rP @ rP) * math.tanh(Vx / 0.5) * a
        sk = tyre.p["sigma_k"]
        sa = tyre.p["sigma_a"]
        dk = (-Vsx - abs(Vx) * slip_k) / sk
        da = (-Vsy - abs(Vx) * slip_a) / sa
        if out is not None:
            out.update({f"{which}_Fx": Fx, f"{which}_Fy": Fy, f"{which}_Fz": Fz, f"{which}_Mz": Mz,
                        f"{which}_kappa": slip_k, f"{which}_alpha": alp, f"{which}_gamma": gamma,
                        f"{which}_pen": pen, f"{which}_Vx": Vx})
            out[f"{which}_P"] = P
        return F, rP, Mz * n + Mrr, dk, da

    # ------------------------------------------------------------------ equations of motion
    def deriv(self, x, inp: Inputs, out: dict | None = None):
        q = x[:NQ]
        u = x[NQ:2 * NQ].copy()
        if self.locked:
            u[self.locked] = 0.0
        sl = x[2 * NQ:]
        r, R, Jv, av, Jw, aw = self.kinematics(q, u)
        m = self.mass
        I = self.I  # noqa: E741
        w_b = np.einsum("bij,j->bi", Jw, u)  # body-frame angular velocities
        Iw = np.einsum("bij,bj->bi", I, w_b)
        M = np.einsum("b,bki,bkj->ij", m, Jv, Jv) + np.einsum("bki,bkl,blj->ij", Jw, I, Jw)
        Fb = self.mg - m[:, None] * av
        Tb = -np.einsum("bij,bj->bi", I, aw) - np.cross(w_b, Iw)
        f = np.einsum("bki,bk->i", Jv, Fb) + np.einsum("bki,bk->i", Jw, Tb)

        # tyres
        dsl = np.zeros(4)
        for k, (which, bw, bc) in enumerate((("front", IB["fwheel"], IB["forklow"]),
                                             ("rear", IB["rwheel"], IB["swingarm"]))):
            c = r[bw]
            v_c = Jv[bw] @ u
            w_wheel = R[bw] @ w_b[bw]
            w_carrier = R[bc] @ w_b[bc]
            F, rP, Mn, dk, da = self._contact(which, c, R[bw], v_c, w_wheel, w_carrier, sl[2 * k], sl[2 * k + 1], out)
            f += Jv[bw].T @ F + Jw[bw].T @ (R[bw].T @ (_cross(rP, F) + Mn))
            dsl[2 * k] = dk
            dsl[2 * k + 1] = da

        # suspension
        sf, sr = self.sus.get("front"), self.sus.get("rear")
        tk, hk = self.sus.get("topout_k", 0.0), self.sus.get("hardstop_k", 0.0)
        if sf and IX["fork"] not in self.locked:
            f[IX["fork"]] -= susp_force(q[IX["fork"]], u[IX["fork"]], sf, tk, hk)
        if sr and IX["swing"] not in self.locked:
            if self.shock is not None:
                s, sd, ds = self.shock_state(q[IX["swing"]], u[IX["swing"]])
                Fs = susp_force(s, sd, self.shock_prm, *self.shock_stops)
                f[IX["swing"]] -= Fs * ds
                if out is not None:
                    out["shock_s"], out["shock_F"], out["shock_mr"] = s, Fs, ds / self.shock.dwheel_dth(q[IX["swing"]])
            else:
                arm = sr["arm"]
                f[IX["swing"]] -= arm * susp_force(arm * q[IX["swing"]], arm * u[IX["swing"]], sr, tk, hk)

        # frame compliance: lumped elastic hinges between the rear frame and the steering head
        if self.frame_compliance:
            for k, name in enumerate(FRAME_Q):
                i = IX[name]
                f[i] -= self.fk[k] * q[i] + self.fc[k] * u[i]

        # steering: rider torque, damping, lock stops
        st = self.steer
        d = q[IX["steer"]]
        lock = math.radians(st.get("lock_deg", 90))
        tq = inp.steer_torque - st.get("damping", 0.0) * u[IX["steer"]]
        if abs(d) > lock:
            tq -= st.get("lock_k", 0.0) * (d - math.copysign(lock, d)) + 5.0 * u[IX["steer"]]
        f[IX["steer"]] += tq

        # rider upper body: passive trunk spring-damper about a commanded neutral, posture torque, end stops
        if self.rider_dof:
            rp = self.rprm
            il, ih = IX["lean"], IX["hunch"]
            lean, hunch = q[il], q[ih]
            f[il] -= rp["lean_k"] * (lean - inp.lean_cmd) + rp["lean_c"] * u[il]
            f[ih] -= rp["hunch_k"] * (hunch - inp.hunch_cmd) + rp["hunch_c"] * u[ih]
            f[ih] += self.hunch_t0
            lim = math.radians(rp["lean_max_deg"])
            for i, a in ((il, lean), (ih, hunch)):
                if abs(a) > lim:
                    f[i] -= 20.0 * rp["lean_k"] * (a - math.copysign(lim, a)) + 2.0 * rp["lean_c"] * u[i]

        # drive and brakes (relative spin coordinates)
        G = self.motor.get("gear_ratio", 1.0)
        eta = self.motor.get("gear_efficiency", 1.0)
        Tm = inp.motor_torque
        wr_rel = u[IX["spin_r"]]
        Tw = G * Tm * (eta if Tm * wr_rel >= 0 else 1.0 / eta)
        oe = self.brakes.get("omega_eps", 0.5)
        f[IX["spin_r"]] += Tw - inp.brake_rear * math.tanh(wr_rel / oe)
        f[IX["spin_f"]] -= inp.brake_front * math.tanh(u[IX["spin_f"]] / oe)

        # aerodynamic drag at the centre of pressure
        if self.aero["CdA"] > 0:
            bc = IB["chassis"]
            wN = R[bc] @ w_b[bc]
            rp = R[bc] @ self.aero_r
            v = Jv[bc] @ u + _cross(wN, rp)
            vh = np.array([v[0], v[1], 0.0])
            sp = math.sqrt(vh @ vh)
            Fd = -0.5 * self.aero["rho"] * self.aero["CdA"] * sp * vh
            f += Jv[bc].T @ Fd + Jw[bc].T @ (R[bc].T @ _cross(rp, Fd))

        # rider's feet: roll support at standstill / walking pace
        if inp.feet > 0:
            f[IX["roll"]] -= inp.feet * (3000.0 * q[IX["roll"]] + 600.0 * u[IX["roll"]])

        # solve
        ud = np.zeros(NQ)
        fr = self.free
        if self.locked:
            ud[fr] = np.linalg.solve(M[np.ix_(fr, fr)], f[fr])
        else:
            ud = np.linalg.solve(M, f)
        xd = np.empty(NX)
        xd[:NQ] = u
        xd[NQ:2 * NQ] = ud
        xd[2 * NQ:] = dsl
        if out is not None:
            out["r"] = r
            out["R"] = R
            out["ud"] = ud
            out["Tw"] = Tw
        return xd

    # ------------------------------------------------------------------ helpers
    def state(self, q=None, u=None, slips=None):
        x = np.zeros(NX)
        if q is not None:
            x[:NQ] = q
        if u is not None:
            x[NQ:2 * NQ] = u
        if slips is not None:
            x[2 * NQ:] = slips
        return x

    def rolling_state(self, v: float, q=None):
        """Upright straight running at speed v (wheel spins from the loaded radius)."""
        q = np.zeros(NQ) if q is None else np.array(q, float)
        x = self.state(q)
        x[NQ + IX["x"]] = v
        out = {}
        self.deriv(x, Inputs(), out)
        for which, idx in (("front", IX["spin_f"]), ("rear", IX["spin_r"])):
            body = "fwheel" if which == "front" else "rwheel"
            c = out["r"][IB[body]]
            reff = c[2] - out[f"{which}_P"][2]
            x[NQ + idx] = v / reff
        # chassis pitch rate is zero; wheel spin is relative to carrier, carriers do not rotate
        return x

    def static_equilibrium(self, v: float = 0.0, q0=None, tol=1e-9, settle: float = 2.0):
        """Solve for z, pitch, fork, swing (and rider hunch) with zero accelerations (upright, straight)."""
        from scipy.optimize import fsolve

        idx = [i for i in (IX["z"], IX["pitch"], IX["fork"], IX["swing"], IX["hunch"]) if i not in self.locked]
        if q0 is None:
            q = np.zeros(NQ)
            kz = self.tyre_f.p["kz"] + self.tyre_r.p["kz"]
            q[IX["z"]] = -self.mass.sum() * self.g / kz
            if IX["fork"] not in self.locked:
                q[IX["fork"]] = 0.02
            if IX["swing"] not in self.locked:
                q[IX["swing"]] = 0.05
        else:
            q = np.array(q0, float)

        def resid(y):
            qq = q.copy()
            qq[idx] = y
            x = self.rolling_state(v, qq) if v > 0 else self.state(qq)
            xd = self.deriv(x, Inputs())
            return xd[NQ:][idx] * 1.0

        # settle dynamically first (the contact / stop forces are only piecewise smooth), then polish
        x = self.rolling_state(v, q) if v > 0 else self.state(q)
        for _ in range(int(settle / 1e-3)):
            x = rk4_step(self, x, Inputs(feet=1.0), 1e-3)
            for k in ("y", "yaw", "roll", "steer", "lean", "twist", "bend"):
                x[NQ + IX[k]] = 0.0
                x[IX[k]] = 0.0
            x[NQ + IX["x"]] = v
            x[IX["x"]] = q[IX["x"]]  # settle in place: do not roll onto a road feature (hump, pothole)
        q = x[:NQ].copy()
        q[IX["x"]] = 0.0
        y0 = q[idx]
        y = fsolve(resid, y0, xtol=tol)
        q[idx] = y
        return self.rolling_state(v, q) if v > 0 else self.state(q)

    def linearize(self, x0, eps=1e-6, inp: Inputs | None = None):
        inp = inp or Inputs()
        n = len(x0)
        A = np.zeros((n, n))
        for i in range(n):
            h = eps * max(1.0, abs(x0[i]))
            xp = x0.copy()
            xm = x0.copy()
            xp[i] += h
            xm[i] -= h
            A[:, i] = (self.deriv(xp, inp) - self.deriv(xm, inp)) / (2 * h)
        return A


def rk4_step(veh: Vehicle, x, inp: Inputs, dt: float):
    k1 = veh.deriv(x, inp)
    k2 = veh.deriv(x + 0.5 * dt * k1, inp)
    k3 = veh.deriv(x + 0.5 * dt * k2, inp)
    k4 = veh.deriv(x + dt * k3, inp)
    return x + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
