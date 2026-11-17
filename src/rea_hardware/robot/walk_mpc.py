"""Controller A: model-predictive footstep / COM planner (robot/mpc.py) + whole-body QP (robot/wbc.py).

Implements the Controller protocol (robot/controller.py). The commanded velocity comes from
``state.extra['cmd_vel']`` = (vx, vy, wz) in the heading frame.

Gait (all timing Prop, tuned in sim):
* STAND: both feet loaded, COM servoed over the centre of the feet. A non-zero command starts walking.
* START: a double-support phase (``t_start``) in which the MPC moves the ZMP toward the first stance foot.
* WALK: steps of single support ``t_ss`` (shorter at higher speed) + double support ``t_ds``. The MPC re-plans
  every ``replan_dt`` from the measured COM state and chooses the next footsteps inside kinematic boxes; the swing
  foot follows a minimum-jerk path to the latest footstep (frozen for the last 20 % of the swing) with a height
  bump. A foot that touches down early (foot sensor > 30 % of body weight after half the swing) ends the swing.
* STOP: with a zero command the MPC brings the COM to rest; once the speed is low and the last step put the feet
  side by side, the robot returns to STAND.

Per tick: whole-body QP with tasks COM (MPC reference + PD), pelvis and torso orientation (upright, heading),
stance feet (zero acceleration), swing foot, posture (default pose, low weight on the legs). The drives get
tau_ff = QP torque and a small joint damping (MIT law kp = 0).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .controller import JointCommand, RobotState
from .description import RobotDescription
from .mpc import LIPMMPC, MPCParams, Region, StepLimit
from .rl.common import default_pose
from .wbc import Task, WholeBodyQP, rot_err

LEFT, RIGHT = 0, 1


def Rz(yaw: float) -> np.ndarray:
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def yaw_of(R: np.ndarray) -> float:
    return math.atan2(R[1, 0], R[0, 0])


def wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


@dataclass
class GaitParams:
    t_start: float = 0.35
    t_ds: float = 0.02  # rev 2: 0.06 -> 0.02 (more of the period in single support: slower swing, cooler hips)
    t_ss_slow: float = 0.38  # single support at 0 m/s
    t_ss_fast: float = 0.26  # at v_fast
    v_fast: float = 2.0
    t_ss_table: tuple | None = ((0.0, 0.50), (1.0, 0.45), (1.5, 0.34), (2.0, 0.26))  # ((speed, single support), ...) interpolated; overrides slow / fast when set
    swing_height: float = 0.07
    h_com: float = 0.66  # COM height above the soles at 0 m/s
    h_com_fast: float = 0.60  # at v_fast (lower COM: more knee bend, longer reach)
    step_width: float = 0.18
    step_x: tuple = (-0.35, 0.66)
    step_y: tuple = (0.08, 0.45)  # rev 2 (was 0.14-0.34): lateral corrections and side-push recovery steps
    replan_dt: float = 0.01
    cmd_eps: float = 0.03
    max_yaw_step: float = 0.35
    max_heading_lead: float = 0.45  # heading may lead the mean foot yaw by at most this (rad)
    zmp_margin_x: float = 0.025
    zmp_margin_y: float = 0.012
    cmd_accel: float = 0.8  # command rate limit, m/s^2
    cmd_yaw_accel: float = 1.5  # rad/s^2
    damping_kd: float = 0.5
    w_com: float = 300.0
    w_swing: float = 60.0
    w_pelvis: float = 20.0
    w_torso: float = 8.0
    kp_swing: float = 600.0
    kd_swing: float = 50.0
    w_swing_rot: float = 20.0
    w_swing_yaw: float | None = None  # weight / gain of the swing foot's yaw row (None: the rotation values)
    kp_swing_yaw: float | None = None
    w_swing_z: float | None = None  # weight of the swing foot's height rows (None: w_swing)
    kp_trunk: float = 150.0  # pelvis / torso orientation gains
    kd_trunk: float = 25.0
    kp_swing_rot: float = 300.0
    w_angmom: float = 0.0
    land_frac: float = 1.0  # swing path ends at this fraction of single support
    descend_mps: float = 0.3  # then the foot moves down until the foot sensor sees contact
    touch_n: float = 40.0  # contact threshold (per-foot sensor)
    k_angmom: float = 10.0
    angmom_w: tuple = (0.0, 0.0, 20.0)  # per-axis weight of centroidal angular momentum damping (x, y, z)
    post_w_upper: float = 0.2  # posture weight of the waist, arms and head
    yaw_r: float = 0.0  # torsional friction of a stance foot, m (|M_z| <= yaw_r F_z); 0 = corner pyramids only
    track_path: bool = True  # heading and lateral path feedback
    heading_filter_s: float = 0.3  # low-pass on the pelvis yaw (it rocks +-2 deg every step)
    k_heading: float = 1.0  # yaw-rate correction per rad of heading error, 1/s
    max_wz_corr: float = 0.3
    k_path_y: float = 0.6  # lateral correction per m of cross-track error, 1/s
    k_speed_i: float = 0.3  # integral of the forward speed error, 1/s (0 = off)
    max_vx_corr: float = 0.25
    k_path_i: float = 0.15  # integral of the cross-track error, 1/s^2 (removes a steady lateral bias)
    max_vy_corr: float = 0.15
    path_reanchor_m: float = 0.5
    step_frame_heading: bool = True  # first footstep box in the heading frame (rev 2) instead of the stance foot's
    k_yaw_i: float = 0.3  # landing-yaw integral gain per step (0 = off)
    k_limb: float = 0.0  # multi-body ZMP: share of the predicted swing-leg momentum rate given to the planner (0 = LIPM)
    swing_profile: str = "cubic"  # xy path of the swing foot: "quintic" (minimum jerk) or "cubic" (minimum RMS
    # acceleration, i.e. the least swing-hip torque squared for a given step)
    freeze_phase: float = 0.75  # the swing target stops following the planner after this share of single support


class MPCController:
    name = "mpc-wbc"

    def __init__(self, desc: RobotDescription, gait: GaitParams | None = None, mpc: MPCParams | None = None,
                 wbc_every: int = 1):
        self.desc = desc
        self.gp = gait or GaitParams()
        self.wbc = WholeBodyQP(desc, yaw_r=self.gp.yaw_r)
        self.mpc = LIPMMPC(mpc or MPCParams(h=self.gp.h_com, reach_x=0.33))
        self.q0 = default_pose(desc)
        self.n = len(desc.joints)
        p = desc.params
        L, W = p["foot_length_m"], p["foot_width_m"]
        self.half_foot = (0.5 * L - self.gp.zmp_margin_x, 0.5 * W - self.gp.zmp_margin_y)
        self.wbc_every = max(1, int(wbc_every))
        groups = [j.group for j in desc.joints]
        leg = {"hip_pitch", "hip_roll", "hip_yaw", "knee", "ankle_pitch", "ankle_roll"}
        self.post_w = np.array([0.02 if g in leg else self.gp.post_w_upper for g in groups])
        names = desc.joint_names
        self.leg_dofs = [np.array([self.wbc.dadr[i] for i, nm in enumerate(names)
                                   if nm.startswith(f"{side}_") and desc.joints[i].group in leg]) for side in ("left", "right")]
        self.reset(None, {})

    # ------------------------------------------------------------------ state
    def reset(self, state: RobotState | None, params: dict) -> None:
        self.mode = "init"
        self.t_prev = None
        self.k = 0
        self.tau = np.zeros(self.n)
        self.cmd_f = np.zeros(3)
        self.psi_f = None
        self.psi_ref, self.p_ref, self.path_err = 0.0, np.zeros(2), (0.0, 0.0)
        self.e_y_int = 0.0
        self.v_int = 0.0
        self.yaw_bias = [0.0, 0.0]
        self.sw_yaw_goal = None
        self._payload: dict = {}
        self.log: list = []

    def _init_from(self, s: RobotState):
        w = self.wbc
        self.foot_p = [w.foot_pose(k)[0] for k in (0, 1)]
        self.foot_yaw = [yaw_of(w.foot_pose(k)[1]) for k in (0, 1)]
        self.heading = yaw_of(w.body_R(w.pelvis))
        c, v = w.com()
        self.cx = np.array([c[0], 0.0, 0.0])
        self.cy = np.array([c[1], 0.0, 0.0])
        self.mode = "stand"
        self.t_mode = s.t
        self.stance = [LEFT, RIGHT]
        self.swing = None
        self.next_steps = None
        self.t_replan = -1.0
        self.n_zero_steps = 0
        self.ground_z = 0.5 * (self.foot_p[0][2] + self.foot_p[1][2])
        self.limb_map = [self._limb_map(k) for k in (0, 1)]
        self.zmp_offset = None
        self.stand_center = 0.5 * (self.foot_p[0][:2] + self.foot_p[1][:2])
        self.h = self.gp.h_com
        self.com_z0 = c[2] - self.ground_z

    # ------------------------------------------------------------------ gait helpers
    def _t_ss(self, v: float) -> float:
        g = self.gp
        if g.t_ss_table:
            vs, ts = zip(*g.t_ss_table)
            return float(np.interp(abs(v), vs, ts))
        a = min(abs(v) / g.v_fast, 1.0)
        return g.t_ss_slow + a * (g.t_ss_fast - g.t_ss_slow)

    def _h_com(self, v: float) -> float:
        g = self.gp
        a = min(abs(v) / g.v_fast, 1.0)
        return g.h_com + a * (g.h_com_fast - g.h_com)

    def _cmd_world(self, cmd: np.ndarray, yaw: float) -> np.ndarray:
        c, s = math.cos(yaw), math.sin(yaw)
        return np.array([c * cmd[0] - s * cmd[1], s * cmd[0] + c * cmd[1]])

    def _start_walk(self, s: RobotState, cmd: np.ndarray):
        self.mode = "start"
        self.t_mode = s.t
        # first swing: the foot on the side of a lateral / turning command, else the left
        first = RIGHT if (cmd[1] < -0.02 or cmd[2] < -0.05) else LEFT
        self.first_swing = first
        self.T_step = self._t_ss(cmd[0])
        self.n_zero_steps = 0

    def _begin_swing(self, s: RobotState, side: int):
        self.mode = "walk"
        self.swing = side
        self.stance = [1 - side]
        self.t_mode = s.t
        v = float(np.linalg.norm(self.cmd[:2]))
        self.T_ss = self._t_ss(v)
        self.T_step = self.T_ss + self.gp.t_ds
        self.sw_p0 = self.foot_p[side].copy()
        self.sw_yaw0 = self.foot_yaw[side]
        self.sw_ref = (self.sw_p0[:2].copy(), np.zeros(2), np.zeros(2))  # pos, vel, acc (xy)
        self.sw_target = self.sw_p0[:2].copy()
        self.sw_yaw_target = self.sw_yaw0
        self.sw_yaw_goal = None
        self.zero_cmd_at_start = float(np.linalg.norm(self.cmd)) < self.gp.cmd_eps

    def _touchdown(self, s: RobotState):
        side = self.swing
        self.foot_p[side] = self.wbc.foot_pose(side)[0]
        self.foot_yaw[side] = yaw_of(self.wbc.foot_pose(side)[1])
        # landing-yaw integral: aim the next swing of this foot off by the yaw it has been landing off
        if self.gp.k_yaw_i > 0 and self.sw_yaw_goal is not None:
            e = wrap(self.foot_yaw[side] - self.sw_yaw_goal)
            self.yaw_bias[side] = float(np.clip(self.yaw_bias[side] + self.gp.k_yaw_i * e, -0.25, 0.25))
        self.stance = [LEFT, RIGHT]
        self.mode = "ds"
        self.t_mode = s.t
        self.last_swing = side
        if self.zero_cmd_at_start:
            self.n_zero_steps += 1
        else:
            self.n_zero_steps = 0

    # ------------------------------------------------------------------ MPC problem
    def _regions(self, s: RobotState) -> tuple[list[Region], list[StepLimit]]:
        g = self.gp
        N, T = self.mpc.p.N, self.mpc.p.T
        horizon = N * T
        wz = self.cmd[2]
        regions: list[Region] = []
        limits: list[StepLimit] = []
        hf = self.half_foot
        t = 0.0
        if self.mode in ("stand", "start"):
            mid = 0.5 * (self.foot_p[0][:2] + self.foot_p[1][:2])
            sep = abs(Rz(-self.heading)[:2, :2] @ (self.foot_p[0][:2] - self.foot_p[1][:2]))[1]
            ds_half = (hf[0], 0.5 * sep + hf[1] - 0.01)
            if self.mode == "stand":
                return [Region(1e9, self.heading, ds_half, center=mid)], []
            t = max(g.t_start - (s.t - self.t_mode), 0.0)
            regions.append(Region(t, self.heading, ds_half, center=mid))
            stance_side = 1 - self.first_swing
            prev_p, prev_yaw, prev_side = self.foot_p[stance_side][:2], self.foot_yaw[stance_side], stance_side
            t_ss = self._t_ss(np.linalg.norm(self.cmd[:2]))
            t += t_ss + g.t_ds
            regions.append(Region(t, prev_yaw, hf, center=prev_p.copy()))
            step_time = t_ss + g.t_ds
        elif self.mode == "walk":
            st = self.stance[0]
            prev_p, prev_yaw, prev_side = self.foot_p[st][:2], self.foot_yaw[st], st
            t = max(self.T_ss - (s.t - self.t_mode), 0.03)
            regions.append(Region(t, prev_yaw, hf, center=prev_p.copy()))
            step_time = self._t_ss(np.linalg.norm(self.cmd[:2])) + g.t_ds
        else:  # ds after a touchdown: ZMP goes to the foot that just landed
            st = self.last_swing
            prev_p, prev_yaw, prev_side = self.foot_p[st][:2], self.foot_yaw[st], st
            t_ss = self._t_ss(np.linalg.norm(self.cmd[:2]))
            t = max(g.t_ds - (s.t - self.t_mode), 0.0) + t_ss
            regions.append(Region(t, prev_yaw, hf, center=prev_p.copy()))
            step_time = t_ss + g.t_ds
        j = 0
        yaw = prev_yaw
        heading = self.heading
        while t < horizon + 1e-9 and j < 4:
            side = 1 - prev_side
            # footstep yaw = the planned heading at its touchdown, within max_yaw_step of the previous foot
            heading = wrap(self.heading + wz * t)
            yaw_new = wrap(yaw + float(np.clip(wrap(heading - yaw), -g.max_yaw_step, g.max_yaw_step)))
            vxy = self._cmd_world(self.cmd, heading)
            lat = (g.step_width if side == LEFT else -g.step_width)
            # nominal: previous foot (nominal) + commanded displacement + lateral offset in the previous foot frame
            # the first box is drawn in the heading frame (bounded by max_yaw_step from the stance foot), not in the
            # stance foot's own frame: a toed-in stance foot would otherwise skew long steps sideways
            yaw_f = yaw if (j > 0 or not g.step_frame_heading) else \
                wrap(yaw + float(np.clip(wrap(self.heading - yaw), -g.max_yaw_step, g.max_yaw_step)))
            prev_nominal = (prev_p if j == 0 else limits[-1].nominal) + vxy * step_time + \
                Rz(yaw_f)[:2, :2] @ np.array([0.0, lat])
            ylo, yhi = g.step_y
            ylim = (ylo, yhi) if side == LEFT else (-yhi, -ylo)
            ref = (prev_p.copy(), yaw_f) if j == 0 else None
            limits.append(StepLimit(g.step_x, ylim, ref, prev_nominal.copy()))
            t += step_time
            regions.append(Region(t, yaw_new, hf, step=j))
            prev_side, yaw = side, yaw_new
            j += 1
        return regions, limits

    def _replan(self, s: RobotState):
        w = self.wbc
        c, v = w.com()
        v_cmd = float(np.linalg.norm(self.cmd[:2]))
        self.h = self._h_com(v_cmd)
        self.mpc.set_height(max(c[2] - self.ground_z, 0.4))
        x0 = np.array([c[0], v[0], self.cx[2]])
        y0 = np.array([c[1], v[1], self.cy[2]])
        regions, limits = self._regions(s)
        N, T = self.mpc.p.N, self.mpc.p.T
        vref = np.zeros((N, 2))
        for k in range(N):
            vref[k] = self._cmd_world(self.cmd, self.heading + self.cmd[2] * (k + 1) * T)
        if self.mode == "stand":
            vref[:] = 0.0
        raw = self._limb_offset(s) if self.gp.k_limb > 0 else None
        self.zmp_offset = raw
        res = self.mpc.solve(x0, y0, regions, limits, vref, None if raw is None else self.gp.k_limb * raw)
        self.cx, self.cy = x0, y0
        self.jerk = res.jerk
        self.plan = res
        self.next_steps = res.steps
        self.step_yaws = [r.yaw for r in regions if r.step is not None]
        self.t_replan = s.t

    # ------------------------------------------------------------------ heading and path feedback
    def _track_path(self, s: RobotState, cmd: np.ndarray, dt: float, moving: bool) -> np.ndarray:
        """Heading and lateral path feedback (rev 2). The reference heading integrates the commanded yaw rate; the
        reference point follows the robot along the path and the command across it (so on a circle it traces the
        commanded radius). Small corrections are added to the yaw-rate and lateral commands: a straight command
        walks a straight line on the starting heading. Re-anchored on the robot whenever it stands."""
        g = self.gp
        w = self.wbc
        c, vc = w.com()
        psi = yaw_of(w.body_R(w.pelvis))
        a = min(dt / max(g.heading_filter_s, 1e-6), 1.0) if dt > 0 else 1.0
        self.psi_f = psi if self.psi_f is None else wrap(self.psi_f + a * wrap(psi - self.psi_f))
        if not g.track_path or not moving or self.mode in ("init", "stand"):
            self.psi_ref, self.p_ref = self.psi_f, c[:2].copy()
            self.path_err = (0.0, 0.0)
            self.e_y_int = 0.0
            self.v_int = 0.0
            return cmd
        self.psi_ref = wrap(self.psi_ref + cmd[2] * dt)
        R = Rz(self.psi_ref)[:2, :2]
        rel = R.T @ (c[:2] - self.p_ref)
        self.p_ref = self.p_ref + R @ np.array([rel[0], cmd[1] * dt])
        e_y = float((R.T @ (c[:2] - self.p_ref))[1])
        if abs(e_y) > g.path_reanchor_m:  # after a big push: come back at most this far, do not chase the old line
            self.p_ref = self.p_ref + R @ np.array([0.0, e_y - math.copysign(g.path_reanchor_m, e_y)])
            e_y = math.copysign(g.path_reanchor_m, e_y)
        e_psi = wrap(self.psi_ref - self.psi_f)
        self.path_err = (e_y, e_psi)
        out = cmd.copy()
        # forward speed: slow integral on the along-track speed error (the planner alone settles a few % short when
        # steps are long); only for forward commands, bounded
        if g.k_speed_i > 0 and cmd[0] > 0.2:
            v_al = float((R.T @ vc[:2])[0])
            self.v_int = float(np.clip(self.v_int + (cmd[0] - v_al) * dt, 0.0, g.max_vx_corr / g.k_speed_i))
            out[0] += g.k_speed_i * self.v_int
        else:
            self.v_int = 0.0
        self.e_y_int = float(np.clip(self.e_y_int + e_y * dt, -g.max_vy_corr / max(g.k_path_i, 1e-6),
                                     g.max_vy_corr / max(g.k_path_i, 1e-6)))
        out[1] += float(np.clip(-g.k_path_y * e_y - g.k_path_i * self.e_y_int, -g.max_vy_corr, g.max_vy_corr))
        out[2] += float(np.clip(g.k_heading * e_psi, -g.max_wz_corr, g.max_wz_corr))
        return out

    # ------------------------------------------------------------------ multi-body ZMP (swing-leg momentum)
    def _limb_map(self, side: int) -> np.ndarray:
        """3x3 map from the foot's linear velocity (relative to the pelvis, leg joints only) to the centroidal
        angular momentum, at the present configuration: A_leg J_leg^-1 restricted to a pure translation."""
        w = self.wbc
        dofs = self.leg_dofs[side]
        A, _ = w.angmom_jac()
        J, _ = w.foot_jac(side)
        try:
            return (A[:, dofs] @ np.linalg.inv(J[:, dofs]))[:, :3]
        except np.linalg.LinAlgError:
            return np.zeros((3, 3))

    def _swing_profile(self, t0: float, dur: float, p0, v0, a0, target) -> callable:
        """Foot acceleration (3,) at time t (from now) of a swing that started (or starts) at t0 (from now; < 0 when
        under way) and lands at t0 + dur: the minimum-jerk xy path from (p0, v0, a0) at max(t0, 0) and the height bump."""
        g = self.gp
        ts = max(t0, 0.0)
        rem = t0 + dur * g.land_frac - ts
        if rem > 0.02:
            c = _min_jerk_coeffs(np.asarray(p0, float), np.asarray(v0, float), np.asarray(a0, float),
                                 np.asarray(target, float), rem)
        else:
            c = None
        T = dur * g.land_frac
        H = g.swing_height

        def acc(t):
            out = np.zeros(3)
            if c is not None and ts <= t <= ts + rem:
                u = t - ts
                out[:2] = 2 * c[2] + 6 * c[3] * u + 12 * c[4] * u * u + 20 * c[5] * u ** 3
            sph = (t - t0) / T
            if 0.0 <= sph <= 1.0:
                out[2] = H * 64 * (6 * sph * (1 - sph) ** 3 - 18 * sph ** 2 * (1 - sph) ** 2 +
                                   6 * sph ** 3 * (1 - sph)) / T ** 2
            return out
        return acc

    def _limb_offset(self, s: RobotState) -> np.ndarray:
        """(N, 2) shift of the centre of pressure from the point-mass ZMP over the horizon, from the planned swing
        feet: dL = M_leg a_foot, offset = (-dL_y, dL_x) / (m g)."""
        g = self.gp
        N, T = self.mpc.p.N, self.mpc.p.T
        times = (np.arange(N) + 1) * T
        steps = self.next_steps if self.next_steps is not None else np.zeros((0, 2))
        t_ss = self._t_ss(float(np.linalg.norm(self.cmd[:2])))
        swings = []  # (side, acc fn)
        if self.mode == "walk":
            side = self.swing
            M = self._limb_map(side)
            self.limb_map[side] = M
            tau = s.t - self.t_mode
            p, v, a = self.sw_ref
            swings.append((side, self._swing_profile(-tau, self.T_ss, p, v, a, self.sw_target)))
            t_next = max(self.T_ss - tau, 0.0) + g.t_ds
            nxt, j = 1 - side, 1
        elif self.mode == "ds":
            t_next = max(g.t_ds - (s.t - self.t_mode), 0.0)
            nxt, j = 1 - self.last_swing, 0
        elif self.mode == "start":
            t_next = max(g.t_start - (s.t - self.t_mode), 0.0)
            nxt, j = self.first_swing, 0
        else:
            return np.zeros((N, 2))
        prev = {0: self.foot_p[0][:2].copy(), 1: self.foot_p[1][:2].copy()}
        if self.mode == "walk":
            prev[self.swing] = self.sw_target.copy()
        while t_next < times[-1] and j < len(steps):
            tgt = steps[j]
            z2 = np.zeros(2)
            swings.append((nxt, self._swing_profile(t_next, t_ss, prev[nxt], z2, z2, tgt)))
            prev[nxt] = tgt
            t_next += t_ss + g.t_ds
            nxt, j = 1 - nxt, j + 1
        mg = self.wbc.mass * 9.81
        off = np.zeros((N, 2))
        for side, acc in swings:
            M = self.limb_map[side]
            for k, t in enumerate(times):
                a = acc(t)
                if a.any():
                    dL = M @ a
                    off[k] += np.array([-dL[1], dL[0]]) / mg
        return off

    # ------------------------------------------------------------------ swing trajectory
    def _swing_ref(self, s: RobotState):
        """(pos 3, vel 3, acc 3, yaw) of the swing foot at time s.t."""
        g = self.gp
        tau = s.t - self.t_mode
        T = self.T_ss * g.land_frac  # the bump and the xy path end here; then the foot seeks the ground
        phase = min(tau / self.T_ss, 1.0)
        if self.next_steps is not None and len(self.next_steps) and phase < g.freeze_phase:
            self.sw_target = self.next_steps[0].copy()
            goal = self.step_yaws[0] if self.step_yaws else self.sw_yaw0
            self.sw_yaw_goal = goal
            self.sw_yaw_target = wrap(goal - self.yaw_bias[self.swing])
        # xy: minimum-jerk re-planned from the current reference state to the target over the remaining time
        p, v, a = self.sw_ref
        rem = max(T - tau, 0.0)
        dt = s.t - (self._t_sw_prev if hasattr(self, "_t_sw_prev") and self._t_sw_prev is not None else s.t)
        self._t_sw_prev = s.t
        if rem > 0.02 and dt > 0:
            if g.swing_profile == "cubic":
                p, v, a = _min_acc_step(p, v, self.sw_target, rem, dt)
            else:
                p, v, a = _min_jerk_step(p, v, a, self.sw_target, rem, dt)
        elif dt > 0:
            p, v, a = self.sw_target.copy(), np.zeros(2), np.zeros(2)
        self.sw_ref = (p, v, a)
        # z: bump 64 s^3 (1 - s)^3 x height over [0, T], then descend at descend_mps until contact
        sph = min(tau / T, 1.0)
        H = g.swing_height
        z = H * 64 * sph ** 3 * (1 - sph) ** 3
        zd = H * 64 * (3 * sph ** 2 * (1 - sph) ** 3 - 3 * sph ** 3 * (1 - sph) ** 2) / T
        zdd = H * 64 * (6 * sph * (1 - sph) ** 3 - 18 * sph ** 2 * (1 - sph) ** 2 + 6 * sph ** 3 * (1 - sph)) / T ** 2
        if tau >= T:
            z, zd, zdd = -g.descend_mps * (tau - T), -g.descend_mps, 0.0
        # the lift-off height offset (a foot can leave the ground tilted) blends out by the end of the swing
        off = self.sw_p0[2] - self.ground_z
        b = 10 * sph ** 3 - 15 * sph ** 4 + 6 * sph ** 5
        bd = (30 * sph ** 2 - 60 * sph ** 3 + 30 * sph ** 4) / T
        bdd = (60 * sph - 180 * sph ** 2 + 120 * sph ** 3) / T ** 2
        z0 = self.ground_z + off * (1 - b)
        zd -= off * bd
        zdd -= off * bdd
        yaw = self.sw_yaw0 + (wrap(self.sw_yaw_target - self.sw_yaw0)) * min(phase / 0.8, 1.0)
        return (np.r_[p, z0 + z], np.r_[v, zd], np.r_[a, zdd], yaw)

    def _sync_payload(self, s: RobotState):
        """Carried payload reported by the task layer (state.extra['payload'] = {body: (kg, pos)}): add it to the
        controller's model so the COM, gravity compensation and contact forces include it."""
        from .sim import add_point_mass

        pl = (s.extra or {}).get("payload") or {}
        if pl == self._payload:
            return
        w = self.wbc
        for body, (kg, pos) in pl.items():
            prev = self._payload.get(body, (0.0, pos))[0]
            if kg != prev:
                add_point_mass(w.mj, w.m, w.d, body, kg - prev, pos)
        self._payload = dict(pl)
        w.mass = float(w.m.body_subtreemass[w.pelvis])

    # ------------------------------------------------------------------ tick
    def __call__(self, s: RobotState) -> JointCommand:
        w = self.wbc
        g = self.gp
        if self.k % self.wbc_every != 0:
            self.k += 1
            return JointCommand(s.q.copy(), np.zeros(self.n), np.zeros(self.n), np.full(self.n, g.damping_kd),
                                self.tau.copy())
        self.k += 1
        self._sync_payload(s)
        w.set_state(s)
        if self.mode == "init":
            self._init_from(s)
        dt = 0.0 if self.t_prev is None else s.t - self.t_prev
        self.t_prev = s.t
        raw = np.asarray((s.extra or {}).get("cmd_vel", np.zeros(3)), float)
        # rate-limit the command (a joystick step becomes a ramp the planner can follow)
        lim = np.array([g.cmd_accel, g.cmd_accel, g.cmd_yaw_accel]) * dt
        self.cmd_f = self.cmd_f + np.clip(raw - self.cmd_f, -lim, lim)
        cmd = self.cmd_f.copy()
        moving_cmd = float(np.linalg.norm(cmd)) > g.cmd_eps
        cmd = self._track_path(s, cmd, dt, moving_cmd)
        self.cmd = cmd
        ff = np.asarray(s.foot_force)

        # ------------------------------------------------ gait state machine
        if self.mode == "stand" and moving_cmd:
            self._start_walk(s, cmd)
        if self.mode == "start" and s.t - self.t_mode >= g.t_start:
            self._begin_swing(s, self.first_swing)
            self._t_sw_prev = None
        elif self.mode == "walk":
            phase = (s.t - self.t_mode) / self.T_ss
            if (phase > 0.6 and ff[self.swing] > g.touch_n) or phase >= 1.4:
                self._touchdown(s)
        elif self.mode == "ds" and s.t - self.t_mode >= g.t_ds:
            c, v = w.com()
            rel = Rz(-self.foot_yaw[1 - self.last_swing])[:2, :2] @ (self.foot_p[self.last_swing][:2] -
                                                                     self.foot_p[1 - self.last_swing][:2])
            if not moving_cmd and self.n_zero_steps >= 2 and np.linalg.norm(v[:2]) < 0.2 and abs(rel[0]) < 0.08:
                self.mode = "stand"
                self.stand_center = 0.5 * (self.foot_p[0][:2] + self.foot_p[1][:2])
                self.t_mode = s.t
                self.stance = [LEFT, RIGHT]
                self.heading = math.atan2(math.sin(self.foot_yaw[0]) + math.sin(self.foot_yaw[1]),
                                          math.cos(self.foot_yaw[0]) + math.cos(self.foot_yaw[1]))
            else:
                self._begin_swing(s, 1 - self.last_swing)
                self._t_sw_prev = None
        if self.mode in ("walk", "ds", "start"):
            self.heading = wrap(self.heading + cmd[2] * dt)
            fy = math.atan2(math.sin(self.foot_yaw[0]) + math.sin(self.foot_yaw[1]),
                            math.cos(self.foot_yaw[0]) + math.cos(self.foot_yaw[1]))
            self.heading = wrap(fy + float(np.clip(wrap(self.heading - fy), -g.max_heading_lead, g.max_heading_lead)))

        # ------------------------------------------------ MPC
        if self.t_replan < 0 or s.t - self.t_replan >= g.replan_dt - 1e-9:
            self._replan(s)
        else:
            dtr = dt
            self.cx = self.mpc.integrate(self.cx, self.jerk[0], dtr)
            self.cy = self.mpc.integrate(self.cy, self.jerk[1], dtr)

        # ------------------------------------------------ tasks
        c, v = w.com()
        tasks: list[Task] = []
        Jc, dJc = w.com_jac()
        kp_c, kd_c = 40.0, 12.0
        a_xy = np.array([self.cx[2], self.cy[2]]) + kp_c * (np.array([self.cx[0], self.cy[0]]) - c[:2]) + \
            kd_c * (np.array([self.cx[1], self.cy[1]]) - v[:2])
        if self.mode == "stand":
            a_xy = 30.0 * (self.stand_center - c[:2]) - 10.0 * v[:2]
            self.cx = np.array([c[0], v[0], 0.0])
            self.cy = np.array([c[1], v[1], 0.0])
        z_ref = self.ground_z + self.h if self.mode != "stand" else self.ground_z + min(self.com_z0, self.gp.h_com)
        a_z = 100.0 * (z_ref - c[2]) - 20.0 * v[2]
        tasks.append(Task(Jc, np.r_[a_xy, a_z] - dJc, g.w_com))
        # centroidal angular momentum damping (the LIPM plan assumes none)
        wa = np.maximum(np.asarray(g.angmom_w, float), g.w_angmom)
        if wa.any():
            Ja, dJa = w.angmom_jac()
            tasks.append(Task(Ja, -g.k_angmom * (Ja @ w.qvel) - dJa, wa))
        # pelvis / torso orientation: upright, heading
        Rd = Rz(self.heading)
        for body, wgt in ((w.pelvis, g.w_pelvis), (w.torso, g.w_torso)):
            Jr, dJr = w.body_rot_jac(body)
            e = rot_err(w.body_R(body), Rd)
            om = Jr @ w.qvel
            tasks.append(Task(Jr, g.kp_trunk * e - g.kd_trunk * om - dJr, wgt))
        # feet
        for k in (0, 1):
            Jf, dJf = w.foot_jac(k)
            vf = Jf @ w.qvel
            pf, Rf = w.foot_pose(k)
            if k in self.stance:
                tasks.append(Task(Jf, -20.0 * vf - dJf, 300.0))
            else:
                pr, vr, ar, yr = self._swing_ref(s)
                Rdf = Rz(yr)
                a_lin = ar + g.kp_swing * (pr - pf) + g.kd_swing * (vr - vf[:3])
                kpr = np.array([g.kp_swing_rot, g.kp_swing_rot,
                                g.kp_swing_rot if g.kp_swing_yaw is None else g.kp_swing_yaw])
                a_rot = kpr * rot_err(Rf, Rdf) - 2 * np.sqrt(kpr) * vf[3:]
                wz_sw = g.w_swing if g.w_swing_z is None else g.w_swing_z
                wy_sw = g.w_swing_rot if g.w_swing_yaw is None else g.w_swing_yaw
                tasks.append(Task(Jf, np.r_[a_lin, a_rot] - dJf,
                                  np.r_[g.w_swing, g.w_swing, wz_sw, g.w_swing_rot, g.w_swing_rot, wy_sw]))
        # posture
        Jp = np.zeros((self.n, w.nv))
        Jp[np.arange(self.n), w.dadr] = 1.0
        a_post = 100.0 * (self.q0 - s.q) - 20.0 * s.qd
        tasks.append(Task(Jp, a_post, self.post_w))
        sol = w.solve(tasks, list(self.stance), s.bus_v, s.qd)
        self.tau = sol["tau"]
        self.last_sol = {"mode": self.mode, "ok": sol["ok"]}
        self.last_tasks = tasks
        return JointCommand(s.q.copy(), np.zeros(self.n), np.zeros(self.n), np.full(self.n, g.damping_kd),
                            self.tau.copy())


def _min_jerk_coeffs(p, v, a, target, T):
    """Quintic coefficients c0..c5 (each shaped like p) from (p, v, a) to (target, 0, 0) in time T."""
    T2, T3, T4, T5 = T * T, T ** 3, T ** 4, T ** 5
    c0, c1, c2 = p, v, a / 2
    d = target - (c0 + c1 * T + c2 * T2)
    dv = -(c1 + 2 * c2 * T)
    da = -(2 * c2)
    M = np.array([[T3, T4, T5], [3 * T2, 4 * T3, 5 * T4], [6 * T, 12 * T2, 20 * T3]])
    c3, c4, c5 = np.linalg.solve(M, np.vstack([d, dv, da]))
    return c0, c1, c2, c3, c4, c5


def _min_acc_step(p, v, target, T, dt):
    """Advance a cubic (minimum integral of squared acceleration) path from (p, v) to (target, 0) in time T by dt."""
    T2, T3 = T * T, T ** 3
    c2 = 3 * (target - p) / T2 - 2 * v / T
    c3 = -2 * (target - p) / T3 + v / T2
    t = min(dt, T)
    return (p + v * t + c2 * t * t + c3 * t ** 3, v + 2 * c2 * t + 3 * c3 * t * t, 2 * c2 + 6 * c3 * t)


def _min_jerk_step(p, v, a, target, T, dt):
    """Advance a 2-D minimum-jerk trajectory from (p, v, a) to (target, 0, 0) in time T by dt."""
    # quintic coefficients per axis
    T2, T3, T4, T5 = T * T, T ** 3, T ** 4, T ** 5
    c0, c1, c2 = p, v, a / 2
    d = target - (c0 + c1 * T + c2 * T2)
    dv = -(c1 + 2 * c2 * T)
    da = -(2 * c2)
    M = np.array([[T3, T4, T5], [3 * T2, 4 * T3, 5 * T4], [6 * T, 12 * T2, 20 * T3]])
    Minv = np.linalg.inv(M)
    cs = Minv @ np.vstack([d, dv, da])  # (3, 2): c3, c4, c5
    c3, c4, c5 = cs
    t = min(dt, T)
    pn = c0 + c1 * t + c2 * t * t + c3 * t ** 3 + c4 * t ** 4 + c5 * t ** 5
    vn = c1 + 2 * c2 * t + 3 * c3 * t * t + 4 * c4 * t ** 3 + 5 * c5 * t ** 4
    an = 2 * c2 + 6 * c3 * t + 12 * c4 * t * t + 20 * c5 * t ** 3
    return pn, vn, an
