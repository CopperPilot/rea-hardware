"""Quasi-static stand controller for Tier 0 (tilt plate, static push). Not a walking controller.

Uses only RobotState: joint encoders, base pose from the state estimator, the gravity direction from the IMU,
and the feet's centre of pressure from corner load cells. The same code can therefore run on hardware.

Three parts, all at the 1 kHz control rate:

1. **Reference posture servo (kinematic).** A reference configuration (base pose + joints, the controller's own
   copy of the generated MJCF) keeps both feet pinned where they stood at reset. Each tick it moves at
   (base twist, 12 leg joint rates), found by damped least squares, so that:
       feet               -> stay at their reset pose (6 + 6 rows, with drift correction)
       COM                -> target, at rate kc   (height along -g held)
       pelvis orientation -> upright along -g, heading held, at rate ko
   COM target = support centre + delta, with d(delta)/dt = -k_cop (measured CoP - support centre), normal to g.
   The integrator leans the body into a steady push or a tilt until the measured CoP is back at the centre of
   the feet. The reference joint angles are the PD targets q_des.
2. **Joint PD (the MIT law on the drives):** kp (q_des - q) - kd qd, with gains from the description.
3. **Feed-forward at the measured state:** bias(q, qd, g)_joints - sum_feet J_c^T w_c. The contact wrenches
   w_c carry the weight (F = -m g, M = 0 about the COM) and are split between the feet by weighted least squares
   (forces cheap, foot moments expensive, lever ``moment_lever``). This is gravity compensation for a two-foot
   stance.

All gains are proposals tuned in sim (Prop).
"""

from __future__ import annotations

import numpy as np

from .controller import JointCommand, RobotState
from .description import LEG_GROUPS, RobotDescription
from .mjcf import build_mjcf
from .sim import _mj, quat_to_R


def _skew(v) -> np.ndarray:
    return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])


def _rot_err(R: np.ndarray, Rd: np.ndarray) -> np.ndarray:
    """Small rotation vector (world) taking R to Rd."""
    E = Rd @ R.T
    return 0.5 * np.array([E[2, 1] - E[1, 2], E[0, 2] - E[2, 0], E[1, 0] - E[0, 1]])


class StandController:
    name = "stand-com-servo"

    def __init__(self, desc: RobotDescription, kc: float = 2.0, ko: float = 3.0, kf: float = 20.0,
                 k_cop: float = 1.0, delta_max: float = 0.12, settle_s: float = 0.3, moment_lever: float = 0.03,
                 damping: float = 1e-6, height_weight: float = 1.0, ki_rate: float = 0.0, measured_com: bool = False, i_max: float = 15.0,
                 posture_scale: float = 1.0, use_balance: bool = True):
        mj = _mj()
        self.mj = mj
        self.desc = desc
        self.m = mj.MjModel.from_xml_string(build_mjcf(desc, floating=True))
        self.d = mj.MjData(self.m)  # measured state
        self.r = mj.MjData(self.m)  # reference configuration
        self.n = len(desc.joints)
        jid = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_JOINT, j.name) for j in desc.joints]
        self.qadr = np.array([self.m.jnt_qposadr[i] for i in jid])
        self.dadr = np.array([self.m.jnt_dofadr[i] for i in jid])
        self.leg = np.array([i for i, j in enumerate(desc.joints) if j.group in LEG_GROUPS])
        self.cols = np.r_[np.arange(6), self.dadr[self.leg]]  # base twist + leg joint rates
        self.lo = np.array([j.range[0] for j in desc.joints])
        self.hi = np.array([j.range[1] for j in desc.joints])
        self.pelvis = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, "pelvis")
        self.feet = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_BODY, f"{s}_foot") for s in ("left", "right")]
        self.soles = [mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_SITE, f"{s}_sole") for s in ("left", "right")]
        self.mass = float(self.m.body_subtreemass[self.pelvis])
        q = np.zeros(self.n)
        for i, j in enumerate(desc.joints):
            q[i] = desc.poses["stand"].get(j.group, desc.poses["stand"].get(j.name, 0.0))
        self.q_stand = q
        self.kp = np.array([desc.gains[j.group][0] for j in desc.joints], float) * posture_scale
        self.kd = np.array([desc.gains[j.group][1] for j in desc.joints], float) * posture_scale
        self.kc, self.ko, self.kf, self.k_cop, self.delta_max = kc, ko, kf, k_cop, delta_max
        self.settle_s, self.lam = settle_s, damping
        self.height_weight = height_weight  # soft hold of the COM height (the lean may crouch)
        self.ki_rate, self.i_max = ki_rate, i_max  # joint integral: kp * ki_rate * int(e), clipped (N m)
        self.tau_i = np.zeros(self.n)
        self.measured_com = measured_com
        w = np.r_[np.ones(3), np.full(3, moment_lever ** 2)]
        self.Winv = np.diag(np.r_[w, w])
        self.use_balance = use_balance
        self.delta = np.zeros(3)
        self.t0 = self.t_prev = None
        self._jp = np.zeros((3, self.m.nv))
        self._jr = np.zeros((3, self.m.nv))
        self.last: dict = {}

    # ------------------------------------------------------------------ helpers
    def _set(self, data, s: RobotState, q: np.ndarray | None = None):
        data.qpos[:3] = s.base_pos
        data.qpos[3:7] = s.base_quat
        data.qpos[self.qadr] = s.q if q is None else q
        R = quat_to_R(s.base_quat)
        data.qvel[:] = 0
        if q is None:
            data.qvel[:3] = s.base_linvel
            data.qvel[3:6] = R.T @ s.base_angvel  # free-joint angular velocity is body-local in MuJoCo
            data.qvel[self.dadr] = s.qd

    def _foot_jac(self, data, k: int) -> np.ndarray:
        self.mj.mj_jacSite(self.m, data, self._jp, None, self.soles[k])
        self.mj.mj_jacBody(self.m, data, None, self._jr, self.feet[k])
        return np.vstack([self._jp, self._jr])

    @property
    def q_des(self) -> np.ndarray:
        return self.r.qpos[self.qadr].copy()

    def reset(self, state: RobotState, params: dict) -> None:
        mj = self.mj
        self.m.opt.gravity[:] = state.gravity
        self._set(self.r, state)  # reference starts at the measured pose
        mj.mj_forward(self.m, self.r)
        self.foot_pos0 = [self.r.site_xpos[k].copy() for k in self.soles]
        self.foot_R0 = [self.r.xmat[b].reshape(3, 3).copy() for b in self.feet]
        R = self.r.xmat[self.pelvis].reshape(3, 3)
        self.yaw0 = float(np.arctan2(R[1, 0], R[0, 0]))
        gh = state.gravity / np.linalg.norm(state.gravity)
        sup = 0.5 * (self.foot_pos0[0] + self.foot_pos0[1])
        self.h0 = float(-gh @ (self.r.subtree_com[self.pelvis] - sup))
        self.delta[:] = 0
        self.tau_i[:] = 0
        self.t0 = self.t_prev = state.t

    # ------------------------------------------------------------------ tick
    def __call__(self, s: RobotState) -> JointCommand:
        mj, m, d, r = self.mj, self.m, self.d, self.r
        if self.t0 is None:
            self.reset(s, {})
        dt = max(s.t - self.t_prev, 0.0)
        self.t_prev = s.t
        self.m.opt.gravity[:] = s.gravity
        g = np.asarray(s.gravity, float)
        gh = g / np.linalg.norm(g)
        P = np.eye(3) - np.outer(gh, gh)

        self._set(d, s)  # measured state
        mj.mj_forward(m, d)

        # --- 1. reference posture servo
        if self.use_balance:
            mj.mj_kinematics(m, r)
            mj.mj_comPos(m, r)
            com_r = r.subtree_com[self.pelvis].copy()
            sup = 0.5 * (self.foot_pos0[0] + self.foot_pos0[1])
            cop = s.extra.get("cop") if s.extra else None
            if s.t - self.t0 > self.settle_s and cop is not None and np.all(np.isfinite(cop)):
                # quasi-static: a steady push / tilt moment = m g (COM - CoP); leaning the COM target by that
                # offset puts the CoP back at the support centre. Low-pass at k_cop (1/s).
                lean = P @ (d.subtree_com[self.pelvis] - cop)
                self.delta += self.k_cop * (lean - self.delta) * dt
                nd = np.linalg.norm(self.delta)
                if nd > self.delta_max:
                    self.delta *= self.delta_max / nd
            # horizontal: measured COM (the reference keeps moving until the real COM arrives); height: reference
            com_h = d.subtree_com[self.pelvis] if self.measured_com else com_r
            e = P @ (sup + self.delta - com_h) + self.height_weight * (self.h0 - float(-gh @ (com_r - sup))) * (-gh)
            Rp = r.xmat[self.pelvis].reshape(3, 3)
            up = -gh
            yaw = float(np.arctan2(Rp[1, 0], Rp[0, 0]))
            eyaw = (self.yaw0 - yaw + np.pi) % (2 * np.pi) - np.pi
            w_des = self.ko * (np.cross(Rp[:, 2], up) + eyaw * up)
            rows, rhs = [], []
            for k in range(2):
                rows.append(self._foot_jac(r, k)[:, self.cols])
                ep = self.foot_pos0[k] - r.site_xpos[self.soles[k]]
                er = _rot_err(r.xmat[self.feet[k]].reshape(3, 3), self.foot_R0[k])
                rhs.append(self.kf * np.r_[ep, er])
            jc = np.zeros((3, m.nv))
            mj.mj_jacSubtreeCom(m, r, jc, self.pelvis)
            mj.mj_jacBody(m, r, None, self._jr, self.pelvis)
            A = np.vstack(rows + [jc[:, self.cols], self._jr[:, self.cols]])
            b = np.r_[rhs[0], rhs[1], self.kc * e, w_des]
            v = A.T @ np.linalg.solve(A @ A.T + self.lam * np.eye(A.shape[0]), b)
            if dt > 0:
                vfull = np.zeros(m.nv)
                vfull[self.cols] = v
                mj.mj_integratePos(m, r.qpos, vfull, dt)
                r.qpos[self.qadr] = np.clip(r.qpos[self.qadr], self.lo, self.hi)
            self.last = {"com_err": e, "delta": self.delta.copy()}

        # --- 3. feed-forward at the measured state
        if self.use_balance:
            com = d.subtree_com[self.pelvis].copy()
            pf = [d.site_xpos[k].copy() for k in self.soles]
            G = np.zeros((6, 12))
            for k in range(2):
                G[:3, 6 * k:6 * k + 3] = np.eye(3)
                G[3:, 6 * k:6 * k + 3] = _skew(pf[k] - com)
                G[3:, 6 * k + 3:6 * k + 6] = np.eye(3)
            x = self.Winv @ G.T @ np.linalg.solve(G @ self.Winv @ G.T, np.r_[-self.mass * g, np.zeros(3)])
            tau_full = d.qfrc_bias.copy()
            for k in range(2):
                tau_full -= self._foot_jac(d, k).T @ x[6 * k:6 * k + 6]
            tau_ff = tau_full[self.dadr]
        else:
            tau_ff = d.qfrc_bias[self.dadr].copy()
        # joint integral (removes the steady PD offset under a sustained load); part of tau_ff on hardware
        qd_ = self.q_des
        if self.use_balance and dt > 0:
            self.tau_i = np.clip(self.tau_i + self.kp * self.ki_rate * (qd_ - s.q) * dt, -self.i_max, self.i_max)
        return JointCommand(qd_, np.zeros(self.n), self.kp, self.kd, tau_ff + self.tau_i)
