"""Whole-body QP controller (inverse dynamics with contact forces), solved with quadprog every control tick.

Decision variables: generalised accelerations ddq (6 floating-base + 26 joint) and a force at each sole corner of
every foot in contact (4 corners x 3, where the corner load cells sit).

    minimise    sum_i  w_i |J_i ddq + dJ_i qd - a_i|^2   (+ small regularisation on ddq and f)
    subject to  M_b ddq + h_b = J_c,b^T f                      floating-base rows of the dynamics (exact)
                f_z >= f_min,  |f_x|, |f_y| <= mu f_z          linearised friction cone per corner
                |T (M_a ddq + h_a - J_c,a^T f)| <= tau_lim     every motor inside its torque-speed envelope
                                                               (T maps the ankle pitch / roll to motors A / B)

The joint torques are then tau = M_a ddq + h_a - J_c,a^T f. The controller keeps its own MuJoCo copy of the model
(generated from the same description) for M, h and the Jacobians; dJ qd comes from a finite difference along qd.
Tasks are rows of (J, a, w): COM, pelvis and torso orientation, stance-foot hold, swing-foot tracking, posture.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .controller import RobotState
from .description import RobotDescription
from .mjcf import build_mjcf
from .sim import _mj, quat_to_R

CORNERS = ("fl", "fr", "bl", "br")


@dataclass
class Task:
    J: np.ndarray  # (k, nv)
    a: np.ndarray  # (k,) desired task acceleration minus dJ qd
    w: np.ndarray | float  # weight per row


def rot_err(R: np.ndarray, Rd: np.ndarray) -> np.ndarray:
    """Rotation vector (world, small-angle form) taking R to Rd."""
    E = Rd @ R.T
    return 0.5 * np.array([E[2, 1] - E[1, 2], E[0, 2] - E[2, 0], E[1, 0] - E[0, 1]])


class WholeBodyQP:
    def __init__(self, desc: RobotDescription, mu: float = 0.6, f_min: float = 2.0, eps_fd: float = 1e-4,
                 yaw_r: float = 0.0):
        mj = _mj()
        self.mj = mj
        self.desc = desc
        self.m = mj.MjModel.from_xml_string(build_mjcf(desc, floating=True))
        self.d = mj.MjData(self.m)
        self.d2 = mj.MjData(self.m)
        m = self.m
        self.nv = m.nv
        jid = [mj.mj_name2id(m, mj.mjtObj.mjOBJ_JOINT, j.name) for j in desc.joints]
        self.qadr = np.array([m.jnt_qposadr[i] for i in jid])
        self.dadr = np.array([m.jnt_dofadr[i] for i in jid])
        self.n = len(desc.joints)
        self.pelvis = mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, "pelvis")
        self.torso = mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, "torso")
        self.feet = [mj.mj_name2id(m, mj.mjtObj.mjOBJ_BODY, f"{s}_foot") for s in ("left", "right")]
        self.soles = [mj.mj_name2id(m, mj.mjtObj.mjOBJ_SITE, f"{s}_sole") for s in ("left", "right")]
        self.corners = [[mj.mj_name2id(m, mj.mjtObj.mjOBJ_SITE, f"{s}_sole_{c}") for c in CORNERS]
                        for s in ("left", "right")]
        self.mu, self.f_min, self.eps = mu, f_min, eps_fd
        # torsional friction: |M_z| of each foot's corner forces about its sole <= yaw_r * (its normal load). The
        # corner pyramids alone allow about mu * 0.1 m * sqrt(2) per newton, about twice what a sole pressed evenly
        # on the floor holds (mu * mean radius, ~0.05 m for 189 x 72 mm). 0 = off.
        self.yaw_r = yaw_r
        self.mass = float(m.body_subtreemass[self.pelvis])
        # motor map (joint torque -> motor torque) and envelope data
        self.Tm = np.eye(self.n)
        B = desc.ankle_matrix()
        Binv = np.linalg.inv(B)
        self.ankles = [(desc.joint_names.index(f"{s}_ankle_pitch"), desc.joint_names.index(f"{s}_ankle_roll"))
                       for s in ("left", "right")]
        for ip, ir in self.ankles:
            self.Tm[np.ix_([ip, ir], [ip, ir])] = Binv
        self.B = B
        specs = [desc.actuators[mo.actuator] for mo in desc.motors]
        self.peak = np.array([a.peak_torque for a in specs])
        self.w0_per_v = np.array([a.no_load_speed(1.0) for a in specs])
        self.knee = np.array([a.knee_fraction for a in specs])
        self._jp = np.zeros((3, self.nv))
        self._jr = np.zeros((3, self.nv))
        self.M = np.zeros((self.nv, self.nv))
        self.last: dict = {}

    # ------------------------------------------------------------------ model state
    def set_state(self, s: RobotState):
        mj, d, d2 = self.mj, self.d, self.d2
        self.m.opt.gravity[:] = s.gravity
        d.qpos[:3] = s.base_pos
        d.qpos[3:7] = s.base_quat
        d.qpos[self.qadr] = s.q
        R = quat_to_R(s.base_quat)
        d.qvel[:3] = s.base_linvel
        d.qvel[3:6] = R.T @ s.base_angvel
        d.qvel[self.dadr] = s.qd
        mj.mj_forward(self.m, d)
        mj.mj_fullM(self.m, d, self.M)
        self.h = d.qfrc_bias.copy()
        # state advanced along qd for dJ qd
        d2.qpos[:] = d.qpos
        mj.mj_integratePos(self.m, d2.qpos, d.qvel, self.eps)
        mj.mj_kinematics(self.m, d2)
        mj.mj_comPos(self.m, d2)
        self.qvel = d.qvel.copy()

    # ------------------------------------------------------------------ jacobians (J, dJ qd)
    def _site_jac(self, data, site: int, rot_body: int | None = None) -> np.ndarray:
        self.mj.mj_jacSite(self.m, data, self._jp, None, site)
        if rot_body is None:
            return self._jp.copy()
        self.mj.mj_jacBody(self.m, data, None, self._jr, rot_body)
        return np.vstack([self._jp, self._jr])

    def _pair(self, f):
        J = f(self.d)
        J2 = f(self.d2)
        return J, (J2 - J) @ self.qvel / self.eps

    def foot_jac(self, k: int):
        return self._pair(lambda dd: self._site_jac(dd, self.soles[k], self.feet[k]))

    def corner_jac(self, k: int, c: int):
        return self._pair(lambda dd: self._site_jac(dd, self.corners[k][c]))

    def body_rot_jac(self, body: int):
        def f(dd):
            self.mj.mj_jacBody(self.m, dd, None, self._jr, body)
            return self._jr.copy()
        return self._pair(f)

    def com_jac(self):
        def f(dd):
            jc = np.zeros((3, self.nv))
            self.mj.mj_jacSubtreeCom(self.m, dd, jc, self.pelvis)
            return jc
        return self._pair(f)

    def angmom_jac(self):
        """Centroidal angular momentum matrix A (L = A qd, about the whole-body COM) and dA qd."""
        def f(dd):
            A = np.zeros((3, self.nv))
            self.mj.mj_angmomMat(self.m, dd, A, self.pelvis)
            return A
        return self._pair(f)

    # ------------------------------------------------------------------ quantities
    def com(self) -> tuple[np.ndarray, np.ndarray]:
        J, _ = self.com_jac()
        return self.d.subtree_com[self.pelvis].copy(), J @ self.qvel

    def foot_pose(self, k: int) -> tuple[np.ndarray, np.ndarray]:
        return self.d.site_xpos[self.soles[k]].copy(), self.d.xmat[self.feet[k]].reshape(3, 3).copy()

    def body_R(self, body: int) -> np.ndarray:
        return self.d.xmat[body].reshape(3, 3).copy()

    def body_angvel(self, body: int) -> np.ndarray:
        J, _ = self.body_rot_jac(body)
        return J @ self.qvel

    # ------------------------------------------------------------------ solve
    def solve(self, tasks: list[Task], stance: list[int], bus_v: float, qd_joint: np.ndarray,
              f_weight: float = 1e-5, ddq_weight: float = 1e-6) -> dict:
        import quadprog

        nv = self.nv
        corners = [(k, c) for k in stance for c in range(4)]
        nf = 3 * len(corners)
        nx = nv + nf
        Jc = np.zeros((nf, nv))
        for i, (k, c) in enumerate(corners):
            Jc[3 * i:3 * i + 3], _ = self.corner_jac(k, c)
        H = np.zeros((nx, nx))
        g = np.zeros(nx)
        for t in tasks:
            w = np.broadcast_to(np.asarray(t.w, float), (t.J.shape[0],))
            JW = t.J.T * w
            H[:nv, :nv] += JW @ t.J
            g[:nv] -= JW @ t.a
        H[:nv, :nv] += ddq_weight * np.eye(nv)
        H[nv:, nv:] += f_weight * np.eye(nf)
        # spread the vertical load over the corners (soft): f_z close to m g / n
        if nf:
            fz_nom = self.mass * 9.81 / len(corners)
            for i in range(len(corners)):
                H[nv + 3 * i + 2, nv + 3 * i + 2] += 1e-4
                g[nv + 3 * i + 2] -= 1e-4 * fz_nom
        H += 1e-8 * np.eye(nx)

        # equality: base dynamics  M_b ddq - Jc_b^T f = -h_b
        Aeq = np.hstack([self.M[:6], -Jc[:, :6].T])
        beq = -self.h[:6]
        rows, rhs = [], []
        # friction pyramid and unilateral contact
        for i in range(len(corners)):
            b = nv + 3 * i
            for vec in ((0, 0, 1), (-1, 0, self.mu), (1, 0, self.mu), (0, -1, self.mu), (0, 1, self.mu)):
                r = np.zeros(nx)
                r[b:b + 3] = vec
                rows.append(r)
                rhs.append(self.f_min if vec == (0, 0, 1) else 0.0)
        if self.yaw_r > 0:
            for k in stance:
                idx = [i for i, (kk, _) in enumerate(corners) if kk == k]
                o = self.d.site_xpos[self.soles[k]]
                mz = np.zeros(nx)
                fzs = np.zeros(nx)
                for i in idx:
                    r = self.d.site_xpos[self.corners[k][corners[i][1]]] - o
                    b = nv + 3 * i
                    mz[b] -= r[1]
                    mz[b + 1] += r[0]
                    fzs[b + 2] = 1.0
                for sg in (1.0, -1.0):  # yaw_r sum fz -+ M_z >= 0
                    rows.append(self.yaw_r * fzs - sg * mz)
                    rhs.append(0.0)
        # motor torque limits: tau_j = M_a ddq + h_a - Jc_a^T f, motor = Tm tau_j
        Ma = self.M[self.dadr]
        Ja = Jc[:, self.dadr].T  # (n, nf)
        A_tau = np.hstack([Ma, -Ja])  # tau_j = A_tau x + h_a
        h_a = self.h[self.dadr]
        A_m = self.Tm @ A_tau
        h_m = self.Tm @ h_a
        wm = qd_joint.copy()
        for ip, ir in self.ankles:
            wm[[ip, ir]] = self.B.T @ qd_joint[[ip, ir]]
        w0 = self.w0_per_v * bus_v
        aw = np.abs(wm)
        lim = np.clip(np.where(aw <= self.knee * w0, self.peak,
                               self.peak * (w0 - aw) / np.maximum(w0 - self.knee * w0, 1e-9)), 0.05 * self.peak,
                      self.peak)
        # motoring direction (sign of w) is limited by the envelope; braking direction keeps the peak
        lim_pos = np.where(wm > 0, lim, self.peak) * 0.98
        lim_neg = np.where(wm < 0, lim, self.peak) * 0.98
        for i in range(self.n):
            rows.append(-A_m[i])
            rhs.append(-(lim_pos[i] - h_m[i]))
            rows.append(A_m[i])
            rhs.append(-(lim_neg[i] + h_m[i]))
        C = np.vstack([Aeq] + [np.array(rows)]).T
        b = np.r_[beq, np.array(rhs)]
        ok = True
        try:
            x = quadprog.solve_qp(H, -g, C, b, 6)[0]
        except ValueError:
            ok = False
            # drop the torque limits (keep dynamics + friction): saturation then happens at the drives
            nfr = 5 * len(corners) + (2 * len(stance) if self.yaw_r > 0 else 0)
            C2 = np.vstack([Aeq] + ([np.array(rows[:nfr])] if nfr else [])).T
            b2 = np.r_[beq, np.array(rhs[:nfr])]
            try:
                x = quadprog.solve_qp(H, -g, C2, b2, 6)[0]
            except ValueError:
                x = np.linalg.lstsq(H, -g, rcond=None)[0]
        ddq, f = x[:nv], x[nv:]
        tau = A_tau @ x + h_a
        self.last = {"ok": ok, "f": f, "ddq": ddq, "corners": corners}
        return {"tau": tau, "ddq": ddq, "f": f, "ok": ok}
